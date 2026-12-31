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
    limit: int | None = None,
    reason: str = '-',
) -> None:
    if not home or paging != 'first' or total_ms <= 10_000 or not uid:
        return
    # Keep failed reads visible even when the daily alias cannot be made.
    identity = ''
    with suppress(Exception):
        secret = os.getenv('ENCRYPTION_SECRET', '')
        if secret.strip():
            day = datetime.now(timezone.utc).date().isoformat()
            day_key = hmac.digest(secret.encode(), f'omi:telemetry:slow-home-first:v1:{day}'.encode(), 'sha256')
            alias = hmac.digest(day_key, uid.encode(), 'sha256').hex()[:32]
            identity = f'utc_day={day} owner_alias={alias} '
    if not identity and status != 503:
        return

    # Keep a minimal event if a timing snapshot fails. Never include exception data.
    timing = ''
    details = 'timings=unavailable'
    with suppress(Exception):
        timing = f'scan_ms={budget.list_scan_ns // 1_000_000} marker_ms={budget.list_markers_ns // 1_000_000} '
        details = (
            f'docs={budget.docs_scanned} exhaustion={budget.exhaustion_reason or "-"} '
            f'sdk_deadline={budget.firestore_deadline_operation or "-"} '
            f'v1_refill_rows={budget.home_v1_refill_rows} v1_replay={budget.home_v1_replay} '
            f'{trace.fields() if trace is not None else ""}'
        )
    # The stdout INFO sampling rule drops most successful-page logs. Keep slow 503s.
    with suppress(Exception):
        logger.log(
            logging.WARNING if status == 503 else logging.INFO,
            'event=slow_home_first_page %shidden=%s %stotal_ms=%d status=%d limit=%s v1_projection=%s reason=%s %s',
            identity,
            hidden,
            timing,
            total_ms,
            status,
            limit,
            budget.home_v1_projection,
            reason,
            details,
        )
