"""Who a mass or marketing send leaves out: accounts that asked for deletion and wait for it."""

import logging
from typing import Callable

from database import deletion_requests
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)


def everyone(_uid: str) -> bool:
    """What ``skips`` returns when the marks could not be read."""
    return True


def skips() -> Callable[[str], bool]:
    """Whether to leave an account out of this run. Call it once per run, never per account."""
    try:
        return deletion_requests.marked_uids().__contains__
    except Exception as error:  # noqa: BLE001 - any failed read means the same
        # Unreadable marks leave everyone out: one missed marketing message does no harm.
        logger.error('mass_sends marks_unreadable error_type=%s', type(error).__name__)
        record_fallback(
            component='other',
            from_mode='mass_send',
            to_mode='mass_send_skipped',
            reason='other',
            outcome='degraded',
            log=logger,
        )
        return everyone
