"""pushd custody rollback gate: is the inventory of pushd producer tokens proven zero for 24 h?

Custody rev 3/5 (SCA-8598; built by SCA-8610). After pushd reaches 0 replicas (R1), repair drains
pushd tokens through the dual-label proof (R2). R3 needs ``pushd_rollback_ready``: the hourly
inventory receipts (``record_pushd_tokens_held`` count plus pushd pods from the same dual LIST)
must be zero, contiguous and span 24 h, and a final operator check must be zero and fresh.
A gauge is never an input: a missing, stale or zero gauge proves nothing. Any gap, failed or
malformed receipt, non-zero count or pushd pod restarts the window. Only then is R4 (the
coverage key back to ``pusher``) a retirement step; the producer-proof floor stays permanent.
"""

import math

WINDOW_SECONDS = 24 * 3600
MAX_GAP_SECONDS = 75 * 60
FINAL_CHECK_SECONDS = 10 * 60


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _zero(receipt) -> bool:
    return (
        isinstance(receipt, dict)
        and _number(receipt.get('captured_at'))
        and receipt.get('count') == 0
        and receipt.get('pushd_pods') == 0
        and not isinstance(receipt.get('count'), bool)
        and not isinstance(receipt.get('pushd_pods'), bool)
    )


def zero_window(receipts, now):
    """``(first, last)`` captured_at of the trailing zero window, or ``None`` if there is none."""
    stamped = sorted(
        (r for r in receipts or () if isinstance(r, dict) and _number(r.get('captured_at'))),
        key=lambda r: r['captured_at'],
    )
    if len(stamped) != len(list(receipts or ())):
        return None  # A receipt without a time cannot be placed, so no window can be trusted.
    first = last = None
    for receipt in stamped:
        if not _zero(receipt) or receipt['captured_at'] > now:
            first = last = None
            continue
        if last is not None and receipt['captured_at'] - last > MAX_GAP_SECONDS:
            first = None
        first = receipt['captured_at'] if first is None else first
        last = receipt['captured_at']
    if last is None or now - last > MAX_GAP_SECONDS:
        return None
    return first, last


def pushd_rollback_ready(receipts, now, final_check, *, replicas_zero: bool) -> bool:
    """True only after R1 (pushd at 0 replicas) and a fresh final zero ending a 24 h zero window."""
    if not replicas_zero:
        return False
    window = zero_window(receipts, now)
    if window is None or window[1] - window[0] < WINDOW_SECONDS:
        return False
    return _zero(final_check) and 0 <= now - final_check['captured_at'] <= FINAL_CHECK_SECONDS
