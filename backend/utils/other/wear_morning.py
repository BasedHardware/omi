"""Frozen trial cohort served by the existing 10:00 silent-device pass."""

import hashlib
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Mapping
from uuid import NAMESPACE_URL, uuid5

import pytz

from database import notifications, silent_device_push_claims as claims
from utils import omi_flags
from utils.product_telemetry import emit_product_event

logger = logging.getLogger(__name__)
MORNING_FLAG_KEY = 'wear-trial-morning-v1'
RESULT = 'Wear Morning Push Experiment Result'
DAY = 86400
TIPS = (
    ('What matters today?', 'Put on Omi and say your top priority out loud. Ask Omi about it tonight.'),
    ('One idea worth keeping', 'Wear Omi on your walk. Say one idea aloud, then look for it in your notes.'),
    ('A head start on tomorrow', 'Put on Omi and talk through the first step of a project you keep putting off.'),
    ('What did you decide?', 'Wear Omi today. After a decision, say what you chose and why so you can find it later.'),
    ('Try a voice note', 'Put on Omi and describe a problem in one minute. Read the summary for a fresh look.'),
    ('Save a good recommendation', 'Wear Omi today. Say the name of a book or place you want to remember.'),
    ('A question for tonight', 'Put on Omi. Say one thing you want to learn today, then ask Omi about it tonight.'),
)
RETURN = (
    'Start with one thought',
    'Put on Omi and say one thing you want to remember today. Tap to check your device.',
)


def roster(now: datetime) -> Mapping[str, Any]:
    """A single bounded point read per pass. The notifications job has no Stripe access."""
    rule = omi_flags.snapshot().rules.get(MORNING_FLAG_KEY)
    if not rule or not rule.active:
        return {}
    try:
        from database import omi_flags as store

        client = store.flags_client()
        if client is None:
            return {}
        row = (
            client.collection('wear_experiments').document(MORNING_FLAG_KEY).get(timeout=3, retry=None).to_dict() or {}
        )
        if 0 <= now.timestamp() - row['as_of'] < 5400 and isinstance(row['members'], dict):
            return row['members']
    except Exception as error:
        logger.error('wear_morning roster unavailable error_type=%s', type(error).__name__)
        return {}
    logger.error('wear_morning stale roster')
    return {}


@dataclass(frozen=True)
class Morning:
    arm: str
    start: int
    end: int

    def daily(self, at: datetime) -> bool:
        return at.timestamp() < self.end

    def record(self, uid: str, at: datetime, zone: str) -> bool:
        # Replayed events have the same identity even after an interrupted Redis write.
        if claims.morning_assigned(uid):
            return True
        if not self.daily(at):
            return False
        event_id = str(uuid5(NAMESPACE_URL, f'{MORNING_FLAG_KEY}/{uid}'))
        if not emit_product_event(
            uid=uid,
            event='$feature_flag_called',
            properties={
                '$feature_flag': MORNING_FLAG_KEY,
                '$feature_flag_response': self.arm,
                f'$feature/{MORNING_FLAG_KEY}': self.arm,
                'starter_type': 'trial',
                'assignment_day': at.astimezone(pytz.timezone(zone)).date().isoformat(),
                '$insert_id': event_id,
            },
        ):
            return False
        claims.mark_morning_assigned(uid, self.arm)
        return True


def arm_for(member_key: str) -> str:
    """The bottom tenth of the frozen SHA-256 membership keys keep usual reminders."""
    return 'control' if int(member_key, 16) < (1 << 256) // 10 else 'test'


def member(roster: Mapping[str, Any], uid: str, user: Mapping[str, Any], at: datetime) -> Morning | None:
    if not roster:
        return None
    sub = user.get('subscription') or {}
    sid = sub.get('stripe_subscription_id')
    if not sid or sub.get('prepaid') or sub.get('provider') == 'play':
        return None
    member_key = hashlib.sha256(f'{uid}:{sid}'.encode()).hexdigest()
    interval = roster.get(member_key)
    if not interval or len(interval) != 2:
        return None
    start, end = interval
    if not (0 < start <= at.timestamp() < end + 28 * DAY and end > start):
        return None
    flag = omi_flags.resolve(MORNING_FLAG_KEY, uid)
    if not flag or not flag.enabled:
        return None
    return Morning(arm_for(member_key), start, end)


def missed_yesterday(uid: str, last: datetime, at: datetime, zone: str) -> bool:
    tz = pytz.timezone(zone)
    yesterday = at.astimezone(tz).date() - timedelta(days=1)
    since = tz.localize(datetime.combine(yesterday, datetime.min.time()), is_dst=None)
    return last < since and notifications.capture_since(uid, last, since, at) is None


def copy_for(at: datetime, zone: str, daily: bool) -> tuple[str, str]:
    return TIPS[at.astimezone(pytz.timezone(zone)).weekday()] if daily else RETURN
