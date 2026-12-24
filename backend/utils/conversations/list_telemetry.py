"""Count distinct owners of slow first Home pages within a single UTC day."""

import hmac
import logging
import os
from contextlib import suppress
from datetime import datetime, timezone

logger = logging.getLogger(__name__)


def record_slow_home_owner(uid: str, *, home: bool, paging: str, total_ms: int) -> None:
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
        logger.info('event=slow_home_first_page utc_day=%s owner_alias=%s', day, alias)
