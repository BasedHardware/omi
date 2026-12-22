"""Process configuration for the Go batch session and compute transports."""

import logging
import math
import os
from urllib.parse import urlsplit

from config.policy.batch import cohort_bucket
from config.rollout_cohorts import runtime_percent, valid_uid

GO_BATCH_BUCKET_PERCENT = 'go-batch-bucket-percent'
# New declared Record recordings only. Independent of the shared owner percent above.
GO_BATCH_DECLARED_RECORD_PERCENT = 'go-batch-declared-record-percent'

logger = logging.getLogger(__name__)


def workerd_url() -> str:
    return os.getenv('GO_BATCH_WORKERD_URL', '').strip()


def workerd_endpoint() -> tuple[str, str]:
    return workerd_url().rstrip('/'), os.getenv('GO_BATCH_WORKERD_AUDIENCE', '').strip()


def session_edge_key() -> str:
    return os.getenv('GO_BATCH_SESSION_EDGE_KEY', '')


def session_receipt_lookup_enabled() -> bool:
    """Enable only after workerd serves the authenticated receipt endpoint."""
    return os.getenv('GO_BATCH_SESSION_RECEIPT_LOOKUP') == 'on'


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


BYOK_SYNC_PERCENT_ENV = 'GO_BATCH_BYOK_SYNC_PERCENT'


def byok_sync_route_contains(uid: str) -> bool:
    """Default 0: BYOK owners' sync uploads stay on Python. 1-100 lets that bucket enroll and admit to Go.

    Go records the request's BYOK funding from the signed owner proof (#27933), as
    Python records ``provider_reason='byok'``; no customer key leaves Python.
    """
    raw = os.getenv(BYOK_SYNC_PERCENT_ENV, '').strip()
    try:
        percent = float(raw) if raw else 0.0
    except ValueError:
        percent = math.nan
    if not 0 <= percent <= 100:
        # Never echo the value: a misplaced secret must not reach the logs.
        logger.warning('%s must be a percent from 0 to 100; BYOK sync uploads stay on Python', BYOK_SYNC_PERCENT_ENV)
        return False
    return percent > 0 and valid_uid(uid) and cohort_bucket(uid, BYOK_SYNC_PERCENT_ENV) < percent


def byok_held_on_python(uid: str, request_keys: bool) -> bool:
    """A BYOK-keyed upload outside the BYOK percent cannot enter the Go session route."""
    return request_keys and not byok_sync_route_contains(uid)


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


def protected_native_record_enabled(uid: str) -> bool:
    return native_record_route_enabled() and native_record_owner_listed(uid)


def external_native_record_candidate(uid: str) -> bool:
    """Static prerequisites only. A current runtime bucket grant is still required."""
    return (
        os.getenv('GO_BATCH_EXTERNAL_NATIVE_RECORD_ROUTE') == 'on'
        and not step0_session_cohort_contains(uid)
        and production_session_cohort()
        and valid_uid(uid)
    )


def external_native_record_enabled(uid: str) -> bool:
    return external_native_record_candidate(uid) and external_session_cohort_contains(uid)


def native_record_cohort_contains(uid: str) -> bool:
    return protected_native_record_enabled(uid) or external_native_record_enabled(uid)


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


def backfill_route_enabled() -> bool:
    """Only explicit opt-in may enroll a new held or journal upload."""
    return os.getenv('GO_BATCH_BACKFILL_ROUTE') == 'on'


def record_wal_route_enabled() -> bool:
    return os.getenv('GO_BATCH_RECORD_WAL_ROUTE') == 'on'


def declared_server_batch_native_record_enabled() -> bool:
    """Opt in to new declared Record claims. Existing claims settle independently."""
    return os.getenv('GO_BATCH_NATIVE_RECORD_DECLARED_SERVER_BATCH_ENABLED') == 'true'


def declared_record_selected(uid: str, content_id: object) -> bool:
    """Whether a new declared Record recording may go to Go. Default 0: none.

    Hashed on the recording's stable content identity, so every retry of one
    recording chooses the same side. Only a fresh `_ramp` grant counts: a missing,
    stale, unreadable or invalid value means 0. Recordings Go already owns resume
    and settle without reading it.
    """
    if not valid_uid(uid) or not isinstance(content_id, str) or not content_id:
        return False
    percent = runtime_percent(GO_BATCH_DECLARED_RECORD_PERCENT, env_default=0.0)
    if isinstance(percent, bool) or not isinstance(percent, (int, float)) or not 0 < percent <= 100:
        return False
    return cohort_bucket(f'{uid}/{content_id}', GO_BATCH_DECLARED_RECORD_PERCENT) < percent
