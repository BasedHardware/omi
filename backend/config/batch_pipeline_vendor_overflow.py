"""GPU-capacity overflow to batch STT vendors (vendor_route_contracts.FLAGS).

One rule for every recording (SCA-5986, David 11-30): inside the vendor-routing cohort, a GPU unit
outside idle allowance processing that has waited for the GPU longer than ``BATCH_VENDOR_OVERFLOW_ENTER_SECONDS`` moves to a vendor,
oldest first, whatever its priority, but only into a free vendor in-flight slot
(``utils.batch_pipeline.overflow_pump``). The legacy-sync capacity fallback keeps its own FRESH
saturation test (``gpu_overflow``): an owner whose legacy sync is still on keeps a new fresh upload
on legacy sync while the FRESH ring is past the threshold with at least ``MIN_READY_UNITS`` waiting.

Read per call, never snapshotted at import. Malformed or out-of-range numbers keep the default.
"""

import math
import os

from config.batch_pipeline import Priority
from config.refactor_switches import default_on as rollout_default_on

ENTER_SECONDS_DEFAULT = 1200.0
SECONDS_MIN = 60.0
SECONDS_MAX = 21600.0
MIN_READY_UNITS_DEFAULT = 300
MIN_READY_UNITS_MAX = 100000
VENDOR_PRIORITIES = (Priority.FRESH, Priority.RECENT, Priority.DEEP)


def overflow_enabled() -> bool:
    """Vendor overflow kill switch (unset is on). False stops deferred and Sync admission overflow."""
    return rollout_default_on(
        'BATCH_VENDOR_OVERFLOW_ENABLED',
        os.getenv('BATCH_VENDOR_OVERFLOW_ENABLED', 'true').strip().lower() != 'false',
    )


def overflow_priorities() -> frozenset[int]:
    """Priorities eligible for vendor overflow; malformed lists keep FRESH only.

    FRESH is always included. Read at admission so expanding beyond FRESH requires an explicit config.
    """
    default = frozenset({int(Priority.FRESH)})
    names = {priority.name.lower(): int(priority) for priority in VENDOR_PRIORITIES}
    tokens = os.getenv('BATCH_VENDOR_OVERFLOW_PRIORITIES', '').strip().lower().split(',')
    tokens = [token.strip() for token in tokens]
    if any(token not in names for token in tokens):
        return default
    return default | frozenset(names[token] for token in tokens)


def legacy_capacity_fallback_enabled() -> bool:
    """Legacy capacity fallback kill switch (unset is on). False queues every upload behind the ring."""
    return rollout_default_on(
        'BATCH_LEGACY_CAPACITY_FALLBACK_ENABLED',
        os.getenv('BATCH_LEGACY_CAPACITY_FALLBACK_ENABLED', 'true').strip().lower() != 'false',
    )


def _number(raw: str | None, default: float, low: float, high: float) -> float:
    raw = (raw or '').strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return value if math.isfinite(value) and low <= value <= high else default


def thresholds() -> tuple[float, float]:
    """``(enter, exit)`` in seconds. ``enter`` is the GPU wait after which a unit may move to a vendor;
    the legacy capacity fallback's saturation stops once the FRESH age falls below ``exit`` (half)."""
    enter = _number(os.getenv('BATCH_VENDOR_OVERFLOW_ENTER_SECONDS'), ENTER_SECONDS_DEFAULT, SECONDS_MIN, SECONDS_MAX)
    return enter, enter / 2


def min_ready_units() -> int:
    """Admissible units of a priority that must be waiting before an old head counts as saturation; it stops
    below half of this."""
    return int(
        _number(os.getenv('BATCH_VENDOR_OVERFLOW_MIN_READY_UNITS'), MIN_READY_UNITS_DEFAULT, 1, MIN_READY_UNITS_MAX)
    )
