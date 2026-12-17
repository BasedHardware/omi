"""Cap on the admissible ready count aggregation (SCA-6363).

Firestore bills a ``count()`` one read per 1,000 index entries it matches, so an uncapped
``ready_for_capacity`` over a backlog of 800k ready rows bills about 800 reads per call. No caller
needs the exact count above its own decision threshold, so each caller passes the smallest cap that
keeps its comparison exact and the store runs ``query.limit(cap).count()``.

A cap ``c`` keeps a threshold comparison exact when ``c`` is strictly above the threshold: a capped
answer equals ``c`` only when the true count is at least ``c``, and then both the capped and the
true count sit on the same side of every ``<``, ``<=``, ``>``, ``>=`` or ``==`` against the
threshold. :func:`above` is that cap.

``BATCH_READY_COUNT_CAP_ENABLED`` is the kill switch. When unset, the cap stays off in Pusher
pending scoped admission and stays on for other processes. False restores uncapped counts.
Read per call.

``BATCH_READY_COUNT_HPA_CAP`` is the cap for the HPA gauge, rendered by the batch-pipeline-worker
chart from its HPA saturation point (see ``hpa_cap``). Unset or malformed leaves the gauge uncapped.
"""

from __future__ import annotations

import math
import os

from config.refactor_modes import default_on

KILL_SWITCH_ENV = 'BATCH_READY_COUNT_CAP_ENABLED'
HPA_CAP_ENV = 'BATCH_READY_COUNT_HPA_CAP'
_enabled_when_unset = True


def configure_pusher_default() -> None:
    global _enabled_when_unset
    _enabled_when_unset = False


def enabled() -> bool:
    if not _enabled_when_unset and not os.getenv(KILL_SWITCH_ENV, '').strip():
        return False
    # Shared kill-switch parser: an unknown value stays on and is logged once.
    return default_on(KILL_SWITCH_ENV)


def above(threshold: object) -> int:
    """The smallest integer cap strictly above ``threshold``: every comparison against it stays exact."""
    if isinstance(threshold, bool) or not isinstance(threshold, (int, float)) or not math.isfinite(threshold):
        raise ValueError('finite numeric threshold required')
    return max(1, math.floor(threshold) + 1)


def effective(cap: int | None) -> int | None:
    """The limit a store applies: None when uncapped or switched off, else a validated positive int."""
    if cap is None or not enabled():
        return None
    if type(cap) is not int or cap < 1:
        raise ValueError('positive integer count cap required')
    return cap


def hpa_cap() -> int | None:
    """The chart-rendered HPA gauge cap, or None (uncapped) when unset or not a positive integer."""
    raw = os.getenv(HPA_CAP_ENV, '').strip()
    if not raw.isdigit():
        return None
    value = int(raw)
    return value if value >= 1 else None
