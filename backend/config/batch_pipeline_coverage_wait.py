"""Default-on admission optimizations; disabling each restores the prior path.

Four independent switches, all default on and all read per call:

* ``SYNC_RECORD_COVERAGE_WAIT_MEMO`` - the coverage-wait memo itself.
* ``SYNC_RECORD_WAIT_MEMO_FIRST`` - consult that memo before ``retain_upload``.
  Off restores the pre-change order (retain first, memo after), which still
  memoizes but spends the retained-copy work on every retry.
* ``SYNC_RECORD_DECODE_FAILURE_MEMO`` - repeat a proven deterministic decode
  failure without decoding or staging the same bytes again. The response stays
  the existing 503; only the work is skipped.
* ``SYNC_DECODE_FAILURE_TERMINAL_REFUSAL`` - answer that proven failure (first
  decode and memo hit alike) with a terminal 400 ``audio_decode_failed`` so the
  phone keeps the file, parks only that recording and drains the rest. Off
  restores the retryable 503, which held every later recording behind it.
"""

import os

from config.batch_pipeline_backlog_release import valid_owner_keys
from config.policy.batch import cohort_bucket

# Each name is read literally here, never through a helper: the flag budget and
# the cross-service deploy contract scan the AST for the name at the getenv
# call, and an indirection makes a live kill switch invisible to both.
_OFF = {'false', '0', 'off'}


def _bounded_seconds(value: str | None, minimum: int, default: int) -> int:
    if value is None:
        return default
    try:
        return min(default, max(minimum, int(value)))
    except ValueError:
        return default


def coverage_wait_ttl_seconds() -> int:
    return _bounded_seconds(os.getenv('SYNC_RECORD_COVERAGE_WAIT_TTL_SECONDS'), 30, 6 * 60 * 60)


def coverage_wait_retry_after_seconds() -> int:
    return _bounded_seconds(os.getenv('SYNC_RECORD_COVERAGE_WAIT_RETRY_AFTER_SECONDS'), 30, 30 * 60)


def coverage_wait_memo_enabled() -> bool:
    return os.getenv('SYNC_RECORD_COVERAGE_WAIT_MEMO', 'true').strip().lower() not in _OFF


def record_wait_memo_first_enabled() -> bool:
    return os.getenv('SYNC_RECORD_WAIT_MEMO_FIRST', 'true').strip().lower() not in _OFF


def decode_failure_memo_enabled() -> bool:
    return os.getenv('SYNC_RECORD_DECODE_FAILURE_MEMO', 'true').strip().lower() not in _OFF


def decode_failure_terminal_refusal_enabled() -> bool:
    return os.getenv('SYNC_DECODE_FAILURE_TERMINAL_REFUSAL', 'true').strip().lower() not in _OFF


def _in_cohort(uid: str, name: str, value: str) -> bool:
    try:
        percent = float(value)
    except ValueError:
        return False
    return 0 < percent <= 100 and cohort_bucket(uid, name) < percent


def coverage_precheck_enabled(uid: str) -> bool:
    return _in_cohort(uid, 'sync-record-coverage-precheck', os.getenv('SYNC_RECORD_COVERAGE_PRECHECK_PERCENT', '0'))


def coverage_recovery_due_at(first_wait: int | None, capture_at: float) -> float:
    """Before the first observation, capture age alone bounds the wait."""
    capture_deadline = capture_at + 28 * 86400
    return capture_deadline if first_wait is None else min(first_wait + 86400, capture_deadline)


def coverage_recovery_enabled(uid: str) -> bool:
    return _in_cohort(uid, 'sync-record-coverage-recovery', os.getenv('SYNC_RECORD_COVERAGE_RECOVERY_PERCENT', '0'))


def coverage_recovery_canary(owner_key: str) -> bool:
    """Extra gate for extending expired waits only. Never gate existing grants or receipt replay."""
    keys = os.getenv('SYNC_RECORD_COVERAGE_RECOVERY_OWNER_KEYS', '').split(',')
    return len(keys) <= 20 and valid_owner_keys(keys) and owner_key in keys


def coverage_recovery_park_at(first_wait: int | None, capture_at: float) -> float:
    # The phone checkpoints before prepare. Leave three daily attempts, even
    # after a lost response. During Redis outages only the capture bound is known.
    return coverage_recovery_due_at(first_wait, capture_at) + 3 * 86400
