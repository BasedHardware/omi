"""Stable owner cohort for pausing paid Listen STT during background capture."""

import os

from config.policy.batch import cohort_bucket, parse_percent


def enabled() -> bool:
    return bool(parse_percent(os.getenv('LISTEN_CLOSE_VENDOR_STT_ON_BACKGROUND_PERCENT', '0')))


def selected(uid: str) -> bool:
    percent = parse_percent(os.getenv('LISTEN_CLOSE_VENDOR_STT_ON_BACKGROUND_PERCENT', '0'))
    return bool(uid and percent and cohort_bucket(uid, 'listen-background-stt') < percent)
