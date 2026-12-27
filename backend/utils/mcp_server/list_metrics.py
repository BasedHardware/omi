"""Read budget observations for hosted get_conversations, independent of the tool registry."""

import logging
import time

from prometheus_client import Histogram

from utils.metric_collectors import reuse_or_create

logger = logging.getLogger(__name__)

SECONDS = reuse_or_create(
    Histogram,
    'omi_mcp_get_conversations_seconds',
    'Time spent in the get_conversations handler after admission',
    ['outcome'],
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 4, 8, 12, 16, 20, 22, 23, 24, 25, 30, 60),
)
DOCUMENTS = reuse_or_create(
    Histogram,
    'omi_mcp_get_conversations_documents',
    'Documents charged to the get_conversations read budget per call',
    ['outcome'],
    buckets=(0, 10, 25, 50, 100, 250, 500, 1000, 2500, 5000, 10000, 20000, 24000, 25000, 50000, 100000, 225000),
)


def observe(started: float, documents: int, success: bool) -> None:
    try:
        outcome = 'success' if success else 'error'
        SECONDS.labels(outcome).observe(time.monotonic() - started)
        DOCUMENTS.labels(outcome).observe(documents)
    except Exception:
        logger.warning('MCP list metric failed')
