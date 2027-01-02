"""Process configuration for the Go batch session and compute transports."""

import logging
import math
import os
import re
from urllib.parse import urlsplit

from config.policy.batch import cohort_bucket
from config.go_routing import Decision, Intake, admits, decide
from config.rollout_cohorts import go_intake_open, runtime_percent, valid_uid

GO_BATCH_BUCKET_PERCENT = 'go-batch-bucket-percent'
MAX_ID_BYTES = 256

logger = logging.getLogger(__name__)


def workerd_url() -> str:
    return os.getenv('GO_BATCH_WORKERD_URL', '').strip()


def workerd_endpoint() -> tuple[str, str]:
    return workerd_url().rstrip('/'), os.getenv('GO_BATCH_WORKERD_AUDIENCE', '').strip()


def go_refuses_id(conversation_id) -> bool:
    """Go holds nothing under such an ID and never answers for it."""
    return (
        conversation_id != conversation_id.strip()
        or len(conversation_id.encode()) > MAX_ID_BYTES
        or any(character in conversation_id for character in '/\x00\r\n')
    )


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


def external_bucket_contains(uid: str) -> bool:
    """The percent bucket alone. It decides only an owner's first move to Go."""
    if not production_session_cohort() or not valid_uid(uid):
        return False
    percent = runtime_percent(GO_BATCH_BUCKET_PERCENT, env_default=0.0)
    return percent > 0 and cohort_bucket(uid, GO_BATCH_BUCKET_PERCENT) < percent


def external_intake_open() -> bool:
    """Operator pause for all external Go intake (rollout_cohorts/go-batch-intake). Absent means paused."""
    return production_session_cohort() and go_intake_open()


def intake_state() -> Intake:
    return Intake.OPEN if external_intake_open() else Intake.PAUSED


def go_decision(uid: str, engine: str | None, *, go_owns_recording: bool = False) -> Decision:
    """The one routing answer (config/go_routing.py) for this owner, pin and recording. Step 0 ignores the pause."""
    if step0_session_cohort_contains(uid):
        return decide(engine, Intake.OPEN, True, go_owns_recording)
    if not production_session_cohort() or not valid_uid(uid):
        return decide(engine, Intake.PAUSED, False, go_owns_recording)
    return decide(engine, intake_state(), external_bucket_contains(uid), go_owns_recording)


def external_session_cohort_contains(uid: str, *, established: bool = False) -> bool:
    """May Go take this external work now? ``established`` means the owner is already in Go custody."""
    return not step0_session_cohort_contains(uid) and admits(go_decision(uid, 'go' if established else None))


def external_batch_rollback_active() -> bool:
    # Operator tools only (go_handback_start). Serving never parks an owner on a zero.
    return production_session_cohort() and runtime_percent(GO_BATCH_BUCKET_PERCENT, env_default=-1.0) == 0


def session_cohort_contains(uid: str, *, established: bool = False) -> bool:
    return admits(go_decision(uid, 'go' if established else None))


def session_bucket_contains(uid: str) -> bool:
    """Percent membership without the pause, for routes that must keep denying a bucket owner while paused."""
    return step0_session_cohort_contains(uid) or external_bucket_contains(uid)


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


def external_native_record_enabled(uid: str, *, go_owns: bool = False) -> bool:
    # A new native Record claim needs the bucket. A recording Go already owns continues whatever the percent
    # says, so late audio is never held for it; only the pause stops it.
    return external_native_record_candidate(uid) and admits(go_decision(uid, 'go' if go_owns else None))


def native_record_cohort_contains(uid: str, *, go_owns: bool = False) -> bool:
    return protected_native_record_enabled(uid) or external_native_record_enabled(uid, go_owns=go_owns)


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


def compute_route() -> str:
    """The Go queue this GPU worker serves: Parakeet's, or the Cohere lane (SCA-11819). Never both."""
    route = os.getenv('BATCH_PIPELINE_GO_COMPUTE_ROUTE', '').strip() or 'parakeet'
    if route not in {'parakeet', 'cohere'}:
        raise ValueError('BATCH_PIPELINE_GO_COMPUTE_ROUTE must be parakeet or cohere')
    return route


def backfill_route_enabled() -> bool:
    """Only explicit opt-in may enroll a new held upload."""
    return os.getenv('GO_BATCH_BACKFILL_ROUTE') == 'on'


def record_wal_route_enabled() -> bool:
    return os.getenv('GO_BATCH_RECORD_WAL_ROUTE') == 'on'


def declared_server_batch_native_record_enabled() -> bool:
    """Opt in to new declared Record claims. Existing claims settle independently."""
    return os.getenv('GO_BATCH_NATIVE_RECORD_DECLARED_SERVER_BATCH_ENABLED') == 'true'


def record_parity_sample_percent() -> int:
    """``shadow:N`` (1-100) on the same switch compares N% of recordings read-only. Only ``true`` can commit."""
    raw = os.getenv('GO_BATCH_NATIVE_RECORD_DECLARED_SERVER_BATCH_ENABLED', '')
    match = re.fullmatch(r'shadow:([1-9][0-9]?|100)', raw)
    return int(match[1]) if match else 0
