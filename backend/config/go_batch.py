"""Process configuration for the Go batch session and compute transports."""

import os


def workerd_url() -> str:
    return os.getenv('GO_BATCH_WORKERD_URL', '').strip()


def workerd_endpoint() -> tuple[str, str]:
    return workerd_url().rstrip('/'), os.getenv('GO_BATCH_WORKERD_AUDIENCE', '').strip()


def session_edge_key() -> str:
    return os.getenv('GO_BATCH_SESSION_EDGE_KEY', '')


def session_log_configured() -> bool:
    return bool(session_edge_key())


def compute_endpoint() -> tuple[str, str] | None:
    if os.getenv('BATCH_PIPELINE_GO_COMPUTE_ENABLED') == '1':
        return os.getenv('BATCH_PIPELINE_GO_COMPUTE_URL', ''), os.getenv('BATCH_PIPELINE_GO_COMPUTE_AUDIENCE', '')
    return None
