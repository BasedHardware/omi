"""Background labels-only rerun after a speaker resolver that ran out of time. Off by default.

An owner is admitted when ``SPEAKER_LABEL_RERUN_ENABLED`` is on and the owner is on
``SPEAKER_LABEL_RERUN_OWNERS`` (owner tags, the first 12 hex of sha256(uid), comma-separated; ``*`` admits
everyone; kept in Secret Manager, never in Git) or inside ``SPEAKER_LABEL_RERUN_PERCENT`` of a stable uid hash.
"""

import hashlib
import math
import os

from config.policy.batch import cohort_bucket

COHORT_SALT = 'speaker-label-rerun'
# Worst case one run holds a whole backend-sync instance (2 vCPU / 6 GiB) for 120 s, about $0.0076; two runs
# share one at about $0.0038 each. 5,000 runs a day keep the cost under about $40 a day. Counted twice per UTC
# day: queued runs and started runs (retries included). Raise it only after the 20-owner stage measures the cost.
DEFAULT_DAILY_CAP = 5000
# The pass that timed out persists its row after its notes; the rerun reads the stored row after that.
DEFAULT_DELAY_SECONDS = 300
# Reruns per backend-sync instance at once, so End jobs keep the shared postprocess threads.
DEFAULT_CONCURRENCY = 2


def enabled() -> bool:
    return os.getenv('SPEAKER_LABEL_RERUN_ENABLED', '').strip().lower() in ('1', 'true', 'on', 'yes')


def owner_tag(uid: str) -> str:
    return hashlib.sha256(str(uid).encode()).hexdigest()[:12]


def _percent() -> float:
    try:
        value = float(os.getenv('SPEAKER_LABEL_RERUN_PERCENT', '0'))
    except ValueError:
        return 0.0
    return min(100.0, max(0.0, value)) if math.isfinite(value) else 0.0


def owner_admitted(uid: str) -> bool:
    if not enabled() or not uid:
        return False
    listed = {tag.strip().lower() for tag in os.getenv('SPEAKER_LABEL_RERUN_OWNERS', '').split(',')}
    listed.discard('')
    if '*' in listed or owner_tag(uid) in listed:
        return True
    percent = _percent()
    return percent > 0 and cohort_bucket(uid, COHORT_SALT) < percent


def _positive_int(name: str, default: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except ValueError:
        return default
    return value if value > 0 else default


def daily_cap() -> int:
    return _positive_int('SPEAKER_LABEL_RERUN_DAILY_CAP', DEFAULT_DAILY_CAP)


def delay_seconds() -> int:
    return _positive_int('SPEAKER_LABEL_RERUN_DELAY_SECONDS', DEFAULT_DELAY_SECONDS)


def concurrency() -> int:
    return _positive_int('SPEAKER_LABEL_RERUN_CONCURRENCY', DEFAULT_CONCURRENCY)
