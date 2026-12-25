"""TEMPORARY, remove by 2027-01-31: lifts Omi Pro's 1,000 questions a month for chosen accounts, or for all of Pro.

The live document ``ops_kill_switches/pro_question_limit`` decides, and no document means nobody. It goes away in one
of two ways: lifting becomes the rule for Pro and only ``DAILY_STOP`` stays, or the 1,000 stays and this file goes.
"""

from datetime import datetime, timedelta, timezone
import logging
from typing import Any, Mapping

from database import stripe_checkout, users as users_db
from database.firestore_read_scope import request_read_budget
from models.users import PlanType
from utils.observability.fallback import record_fallback
from utils.storefront_copy import chat_at_cap
from utils.user_language import normalize_user_language

logger = logging.getLogger(__name__)

SETTING = 'pro_question_limit'
# Against scripts and resale. About twice the busiest day anyone has had.
DAILY_STOP = 500


def lifted(uid: str) -> bool:
    """False when the setting cannot be read, so the monthly limit holds."""
    # A slow read here must not use up the caller's own time budget and fail its plan read.
    token = request_read_budget.set(None)
    try:
        try:
            return stripe_checkout.rollout(uid, SETTING, timeout=1.0) != 'legacy'
        except Exception:
            # A second try, because a refusal here pauses chat on the phone until the month ends.
            return stripe_checkout.rollout(uid, SETTING, timeout=1.0) != 'legacy'
    except Exception as error:
        logger.warning('Pro question limit setting unreadable, the monthly limit holds: %s', type(error).__name__)
        record_fallback(
            component='feature_flags',
            from_mode=SETTING,
            to_mode='legacy',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )
        return False
    finally:
        request_read_budget.reset(token)


def tomorrow() -> int:
    """Questions are counted per UTC day."""
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    return int((today + timedelta(days=1)).timestamp())


def reader_language(uid: str) -> str | None:
    """None, which reads as English, when it is unset or unreadable."""
    try:
        return normalize_user_language(users_db.get_user_language_preference(uid))
    except Exception:
        return None


def apply(uid: str, usage: Mapping[str, Any], quota: dict[str, Any]) -> dict[str, Any]:
    """Pro's chat quota with the lifted limit in it and, once chat stops, the words for it."""
    # Below one day's stop there is nothing to lift, which spares almost every account the read.
    is_lifted = quota['used'] >= DAILY_STOP and lifted(uid)
    if is_lifted:
        today = usage['questions_today']
        # `limit` is what screens show, `stops_at` what the month's count is held to today: never less than unlifted.
        stops_at = max(quota['limit'] or 0, quota['used'] - today + DAILY_STOP)
        quota.update(limit=None, stops_at=stops_at, allowed=today < DAILY_STOP)
        if not quota['allowed']:
            quota['reset_at'] = tomorrow()
    if not quota['allowed']:
        # The top plan has nothing to upgrade to: say when chat is back instead.
        quota['chat_at_cap'] = chat_at_cap(
            PlanType.unlimited_v2.value, quota['reset_at'], reader_language(uid), for_the_day=is_lifted
        )
    return quota
