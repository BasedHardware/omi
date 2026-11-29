"""Stable account assignment for the faster full-summary rollout."""

from config.policy.batch import cohort_bucket
from config.refactor_modes import default_on

FASTER_SUMMARY_ENV = 'FASTER_SUMMARY_ENABLED'


def assigned(uid: str) -> bool:
    return bool(uid) and default_on(FASTER_SUMMARY_ENV) and cohort_bucket(uid, 'faster-summary-v1') < 1
