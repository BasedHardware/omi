"""Count distinct owners of slow first Home pages within a single UTC day."""

import hmac
import logging
import os
from contextlib import suppress
from datetime import datetime, timezone

from utils.observability.home_reads import HomeReads
from utils.other.list_budget import ListReadBudget

logger = logging.getLogger(__name__)


def record_slow_home_owner(
    uid: str,
    *,
    home: bool,
    paging: str,
    total_ms: int,
    budget: ListReadBudget,
    hidden: int | None,
    trace: HomeReads | None = None,
    status: int = 200,
) -> None:
    if not home or paging != 'first' or total_ms <= 10_000 or not uid:
        return
    # A telemetry failure must not lose a prepared page or log exception data.
    with suppress(Exception):
        secret = os.getenv('ENCRYPTION_SECRET', '')
        if not secret.strip():
            return
        day = datetime.now(timezone.utc).date().isoformat()
        day_key = hmac.digest(secret.encode(), f'omi:telemetry:slow-home-first:v1:{day}'.encode(), 'sha256')
        alias = hmac.digest(day_key, uid.encode(), 'sha256').hex()[:32]
        logger.info(
            'event=slow_home_first_page utc_day=%s owner_alias=%s hidden=%s scan_ms=%d marker_ms=%d total_ms=%d status=%d %s',
            day,
            alias,
            hidden,
            budget.list_scan_ns // 1_000_000,
            budget.list_markers_ns // 1_000_000,
            total_ms,
            status,
            trace.fields() if trace is not None else '',
        )
