"""Counts new accounts that get no paywall because their app version is hidden for store review.

A version in review has almost no sign-ups; a released one has dozens a day. The alert
``omi-app-review-hidden-live-version`` fires on this count, so a released version left in
``app_review_config.hidden_versions`` is caught without store credentials or the lifecycle sweep.
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

import database.users as users_db
from database.app_review_config import version_is_hidden
from database.redis_db import claim_hidden_paywall_signup
from utils.metrics import OMI_APP_REVIEW_HIDDEN_SIGNUPS_TOTAL

logger = logging.getLogger(__name__)

NEW_ACCOUNT_AGE = timedelta(hours=24)
_PLATFORMS = ('ios', 'android')


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def record_hidden_signup(uid: str, platform: Optional[str], app_version: Optional[str]) -> None:
    """Call only when the paywall was hidden. Telemetry: a failed read counts nothing and never raises."""
    normalized = platform.strip().lower() if isinstance(platform, str) else ''
    try:
        if normalized not in _PLATFORMS or not version_is_hidden(normalized, app_version):
            return
        signed_up_at = users_db.get_signup_at(uid)
        # Not stamped yet means the first request is still in flight; the app's next read counts it.
        if not isinstance(signed_up_at, datetime) or _now_utc() - signed_up_at > NEW_ACCOUNT_AGE:
            return
        if not claim_hidden_paywall_signup(uid):
            return
    except Exception as e:  # noqa: BLE001 - telemetry beside the subscription read
        logger.warning('hidden paywall signup check failed uid=%s: %s', uid, type(e).__name__)
        return
    OMI_APP_REVIEW_HIDDEN_SIGNUPS_TOTAL.labels(platform=normalized).inc()
    logger.warning('hidden paywall signup uid=%s platform=%s version=%s', uid, normalized, app_version)
