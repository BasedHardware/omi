"""Process configuration for the Go batch session and compute transports."""

import logging
import os
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)


def workerd_url() -> str:
    return os.getenv('GO_BATCH_WORKERD_URL', '').strip()


def workerd_endpoint() -> tuple[str, str]:
    return workerd_url().rstrip('/'), os.getenv('GO_BATCH_WORKERD_AUDIENCE', '').strip()


def session_edge_key() -> str:
    return os.getenv('GO_BATCH_SESSION_EDGE_KEY', '')


def production_session_cohort() -> bool:
    return os.getenv('OMI_ENV_STAGE') == 'prod'


def session_cohort_contains(uid: str) -> bool:
    """Keep the custody cohort in place while Go owns uploads, even during a transport outage."""
    owners = [item.strip() for item in os.getenv('GO_BATCH_SESSION_UID_ALLOWLIST', '').split(',') if item.strip()]
    return uid in owners and (not production_session_cohort() or len(owners) == 1)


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
