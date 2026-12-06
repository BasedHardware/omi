"""The owner's capture timezone for outline clock times (``CONVERSATIONS_V3_SURGICAL_COHESION``, default on).

The outline reads ``[L1 09:14]`` marks: in the owner's local zone the model sees the day as the owner lived it
(morning, lunch, evening). Off, or with no stored zone, every mark stays UTC as before.
"""

import logging
from datetime import timezone, tzinfo
from zoneinfo import ZoneInfo

from config.conversations_v3 import surgical_cohesion_enabled
from utils.executors import db_executor, run_blocking

logger = logging.getLogger(__name__)


def capture_timezone(uid) -> tzinfo:
    """The stored ``users.time_zone`` (process-cached ten minutes), UTC when unknown or invalid."""
    if not surgical_cohesion_enabled():
        return timezone.utc
    try:
        import database.notifications as notification_db

        name = notification_db.get_cached_user_time_zone(uid)
        return ZoneInfo(name) if name else timezone.utc
    except Exception as error:
        logger.warning('event=v3_capture_timezone outcome=utc exception_type=%s', type(error).__name__)
        return timezone.utc


async def outline_timezone(uid) -> tzinfo:
    if not surgical_cohesion_enabled():
        return timezone.utc
    return await run_blocking(db_executor, capture_timezone, uid)
