"""Process configuration for the Go batch session and compute transports."""

import logging
import os
from urllib.parse import urlsplit

from config.policy.batch import cohort_bucket
from config.rollout_cohorts import runtime_percent, valid_uid

GO_BATCH_BUCKET_PERCENT = 'go-batch-bucket-percent'
STEP0_DAILY_ATTEMPTS_ENV = 'GO_BATCH_STEP0_DAILY_ATTEMPTS'
DEFAULT_STEP0_DAILY_ATTEMPTS = 20000
MAX_STEP0_DAILY_ATTEMPTS = 100000

logger = logging.getLogger(__name__)


def step0_daily_attempts() -> int:
    """Per-UTC-day cap on Step 0 cohort admission attempts before the Firestore pin read."""
    raw = os.getenv(STEP0_DAILY_ATTEMPTS_ENV)
    if raw is None or not raw.strip():
        return DEFAULT_STEP0_DAILY_ATTEMPTS
    try:
        parsed = int(raw.strip())
    except ValueError:
        # Never echo the raw value: a misplaced secret must not reach the logs.
        logger.warning(
            '%s must be a positive integer; using default %d',
            STEP0_DAILY_ATTEMPTS_ENV,
            DEFAULT_STEP0_DAILY_ATTEMPTS,
        )
        return DEFAULT_STEP0_DAILY_ATTEMPTS
    if parsed < 1:
        logger.warning(
            '%s must be >= 1; using default %d',
            STEP0_DAILY_ATTEMPTS_ENV,
            DEFAULT_STEP0_DAILY_ATTEMPTS,
        )
        return DEFAULT_STEP0_DAILY_ATTEMPTS
    return min(parsed, MAX_STEP0_DAILY_ATTEMPTS)


def workerd_url() -> str:
    return os.getenv('GO_BATCH_WORKERD_URL', '').strip()


def workerd_endpoint() -> tuple[str, str]:
    return workerd_url().rstrip('/'), os.getenv('GO_BATCH_WORKERD_AUDIENCE', '').strip()


def session_edge_key() -> str:
    return os.getenv('GO_BATCH_SESSION_EDGE_KEY', '')


def production_session_cohort() -> bool:
    return os.getenv('OMI_ENV_STAGE') == 'prod'


def step0_session_cohort_contains(uid: str) -> bool:
    """The protected UID is independent of the external ramp."""
    owners = [item.strip() for item in os.getenv('GO_BATCH_SESSION_UID_ALLOWLIST', '').split(',') if item.strip()]
    return uid in owners and (not production_session_cohort() or len(owners) == 1)


def external_session_cohort_contains(uid: str) -> bool:
    if not production_session_cohort() or not valid_uid(uid):
        return False
    percent = runtime_percent(GO_BATCH_BUCKET_PERCENT, env_default=0.0)
    return percent > 0 and cohort_bucket(uid, GO_BATCH_BUCKET_PERCENT) < percent


def external_batch_rollback_active() -> bool:
    # A missing or unavailable control closes the admission gate without
    # transferring any custody. Handback needs an observed operator zero.
    return production_session_cohort() and runtime_percent(GO_BATCH_BUCKET_PERCENT, env_default=-1.0) == 0


def session_cohort_contains(uid: str) -> bool:
    return step0_session_cohort_contains(uid) or external_session_cohort_contains(uid)


NATIVE_RECORD_ROUTE_ENV = 'GO_BATCH_NATIVE_RECORD_ROUTE'
NATIVE_RECORD_ALLOWLIST_ENV = 'GO_BATCH_NATIVE_RECORD_UID_ALLOWLIST'


def native_record_route_enabled() -> bool:
    """Closed-valued: unset, empty or ``off`` is off, ``on`` is on, anything else is off."""
    raw = os.getenv(NATIVE_RECORD_ROUTE_ENV)
    if raw is None or raw in ('', 'off'):
        return False
    if raw == 'on':
        return True
    # Never echo the value: a misplaced secret must not reach the logs.
    logger.warning('%s must be on or off; the native record route stays off', NATIVE_RECORD_ROUTE_ENV)
    return False


def native_record_owner_listed(uid: str) -> bool:
    """Explicit internal/test owners only; never the external percentage cohort.

    Independent of the route switch, so a listed owner's Go-owned recordings
    still settle after the route is turned off. Remove an owner only once their
    Go-owned recordings have closed or been handed back.
    """
    if not valid_uid(uid):
        return False
    owners = {item.strip() for item in os.getenv(NATIVE_RECORD_ALLOWLIST_ENV, '').split(',') if item.strip()}
    return uid in owners


def native_record_cohort_contains(uid: str) -> bool:
    """New native recordings route to the Go session log only for listed owners with the route on."""
    return native_record_route_enabled() and native_record_owner_listed(uid)


def session_log_configured() -> bool:
    origin, audience = workerd_endpoint()
    try:
        parsed = urlsplit(origin)
    except ValueError:
        return False
    return (
        len(session_edge_key().encode()) >= 32
        and bool(audience and parsed.hostname)
        and parsed.scheme == 'https'
        and parsed.username is None
        and not (parsed.path or parsed.query or parsed.fragment)
    )


def compute_endpoint() -> tuple[str, str] | None:
    if os.getenv('BATCH_PIPELINE_GO_COMPUTE_ENABLED') != '1':
        return None
    url = os.getenv('BATCH_PIPELINE_GO_COMPUTE_URL', '').strip()
    audience = os.getenv('BATCH_PIPELINE_GO_COMPUTE_AUDIENCE', '').strip()
    if not url or not audience:
        logger.warning('Go batch compute disabled: URL and OIDC audience are required')
        return None
    return url, audience
