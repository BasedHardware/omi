"""Shared durable attempt-budget policy for workers and replay admission."""

import os

from config.llm_spend import background_flex_retry_enabled
from config.policy.batch import cohort_bucket


def live_close_flex_arm(uid: str) -> str | None:
    """Assign equal owner cohorts when Release opts in, up to 5% per arm."""
    if not background_flex_retry_enabled():
        return None
    try:
        percent = int(os.getenv('LISTEN_FINALIZATION_FLEX_COHORT_PERCENT', '0'))
    except ValueError:
        return None
    if not 1 <= percent <= 5:
        return None
    bucket = cohort_bucket(uid, 'listen-finalization-flex-v1')
    if bucket < percent:
        return 'treatment'
    if bucket >= 100 - percent:
        return 'control'
    return None


def worker_http_timeout_seconds() -> int:
    return int(os.getenv('HTTP_LISTEN_FINALIZATION_RUN_TIMEOUT', '1500'))


def replay_enabled() -> bool:
    """Kill switch for replay only; admission keeps its dispatch-mode gate."""
    return os.getenv('LISTEN_FINALIZATION_REPLAY_ENABLED', 'true').strip().lower() in {
        '1',
        'true',
        'yes',
        'on',
    }


def durable_attempt_cap_enabled() -> bool:
    return os.getenv('LISTEN_FINALIZATION_DURABLE_ATTEMPT_CAP_ENABLED', 'true').strip().lower() in {
        '1',
        'true',
        'yes',
        'on',
    }
