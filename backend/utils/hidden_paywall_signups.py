"""Counts new accounts that get no paywall because their app version is hidden for store review.

A version in review has almost no sign-ups; a released one has dozens a day. The alert
``omi-app-review-hidden-live-version`` fires on this count, so a released version left in
``app_review_config.hidden_versions`` is caught without store credentials or the lifecycle sweep.
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from prometheus_client import Counter

from database.app_review_config import version_is_hidden
from database.hidden_paywall_signups import claim_hidden_paywall_signup, get_signup_at
from utils.executors import db_executor, run_blocking, start_background_task

logger = logging.getLogger(__name__)

NEW_ACCOUNT_AGE = timedelta(hours=24)
_PLATFORMS = ('ios', 'android')

# No version label: a series born at 1 is invisible to increase(), so only the pre-registered platforms
# are exported. The log line beside the increment names the version.
OMI_APP_REVIEW_HIDDEN_SIGNUPS_TOTAL = Counter(
    'omi_app_review_hidden_signups_total',
    'New accounts whose app version had its paywall hidden by hidden_versions, counted once each',
    ['platform'],
)
for _platform in _PLATFORMS:
    OMI_APP_REVIEW_HIDDEN_SIGNUPS_TOTAL.labels(platform=_platform)


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def start_hidden_signup_check(uid: str, platform: Optional[str], app_version: Optional[str]) -> None:
    """Check in a detached task, outside the read budget, so a slow read can never delay or fail it."""
    start_background_task(
        run_blocking(db_executor, record_hidden_signup, uid, platform, app_version), name='hidden_paywall_signup'
    )


def record_hidden_signup(uid: str, platform: Optional[str], app_version: Optional[str]) -> None:
    """Call only when the paywall was hidden. Telemetry: a failed read counts nothing and never raises."""
    normalized = platform.strip().lower() if isinstance(platform, str) else ''
    try:
        if normalized not in _PLATFORMS or not version_is_hidden(normalized, app_version):
            return
        signed_up_at = get_signup_at(uid)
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
