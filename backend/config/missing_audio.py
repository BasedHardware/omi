"""Rollout and daily limit of audio accepted after a changed phone id (SCA-9435)."""

import os

from config.policy.batch import cohort_bucket

# About $12 a day at the all-in $0.0808 per audio hour of 2026-12-25. With under $5 of checks, that stays below $20.
DAILY_HOURS = 150


def selected(uid: str) -> bool:
    """``ops_kill``: ``MISSING_AUDIO_ACCEPT_PERCENT`` is a stable percent of accounts, 100 when unset.

    Zero or a malformed value keeps every refusal. Audio already accepted is unaffected.
    """
    try:
        percent = float(os.getenv('MISSING_AUDIO_ACCEPT_PERCENT', '100'))
    except ValueError:
        return False
    return 0 < percent <= 100 and cohort_bucket(uid, 'missing-audio-accept', bits=64) < percent


def daily_seconds() -> float:
    return DAILY_HOURS * 3600.0
