"""Trial education sequence served by the existing 10:00 silent-device pass.

Every trial owner on the published roster gets one lesson a day while the trial lasts, whether
or not Omi recorded yesterday: it teaches the product, it is not a reminder. The lesson is picked
by local days since the trial started, so a trial that joins late starts at its own day. After
the trial the owner is an ordinary account again, served like every other one when the pendant
goes quiet.

Measured under two keys. A trial that started before ``EDU_CUTOVER`` keeps
``wear-trial-morning-v1`` and the arm its membership key always had; a trial that starts at or
after it is ``wear-trial-edu-v1``, 10% control by a hash of the uid alone (the Support email
sequence uses the same rule, so the holdout gets neither channel). Control keeps the usual
reminders and gets no lesson. The Omi rule ``wear-trial-morning-v1`` is the one switch for both.
"""

import hashlib
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo
from typing import Any, Mapping, NamedTuple, Optional, cast
from uuid import NAMESPACE_URL, uuid5

import pytz

from database import silent_device_push_claims as claims
from utils import omi_flags
from utils.observability.fallback import record_fallback
from utils.product_telemetry import emit_product_event

logger = logging.getLogger(__name__)
# The Omi rule that switches the sequence and the roster document's name.
MORNING_FLAG_KEY = 'wear-trial-morning-v1'
EDU_FLAG_KEY = 'wear-trial-edu-v1'
# 2026-12-18 00:00 UTC. A trial that starts at or after it is measured under ``EDU_FLAG_KEY``.
EDU_CUTOVER = 1797552000
EDU_CONTROL_PERCENT = 10
RESULT = 'Wear Morning Push Experiment Result'
CONTROL, TEST = 'control', 'test'
# The publisher refreshes every 40 minutes; a roster older than this is not used.
ROSTER_MAX_AGE_SECONDS = 5400
# Lessons taken per UTC day. The publisher refuses a roster of 3,000 members, and a member has
# one 10:00 a day, so this only binds when something is wrong.
MAX_LESSONS_PER_DAY = 4000
# The sequence is for a new trial. A "trial" that runs for months (159 of the 652 on the roster
# on 2026-12-17 ran 30 days, about 100 a year or more) stops getting a push every morning here
# and is an ordinary account from then on.
LESSON_WINDOW_SECONDS = 31 * 86400
SEND_LOCAL_HOUR = 10


class Lesson(NamedTuple):
    number: int  # the local trial day it is sent on, from 1
    slug: str
    title: str
    body: str
    navigate_to: str


# One per trial day. Each names a thing the shipped app does and opens the page it is on; none
# carries anything the owner said.
_LESSONS = (
    (
        'wear_all_day',
        'Wear Omi all day',
        'Put Omi on this morning and keep it on. It writes a summary of each conversation on its own.',
        '/conversations',
    ),
    (
        'ask_about_yesterday',
        'Ask Omi about yesterday',
        'Open chat and ask what you talked about yesterday. Omi answers from your conversations.',
        '/chat',
    ),
    (
        'tasks',
        'Omi keeps your tasks',
        'Omi picks out the tasks you mention. Open Tasks and check one off.',
        '/action-items',
    ),
    (
        'memories',
        'Omi remembers for you',
        'Omi saves facts about you from your conversations. Open Memories to see what it has learned.',
        '/memories',
    ),
    (
        'omi_for_mac',
        'Omi for Mac',
        'Get it at macos.omi.me and sign in with the same account. It records your calls on the computer.',
        '/settings',
    ),
    (
        'connect_ai',
        'Use Omi in ChatGPT and Claude',
        'Connect them in Settings. They can then answer from your conversations and memories.',
        '/settings',
    ),
    (
        'habit',
        'Make it a habit',
        'Charge Omi overnight and put it on in the morning. Each evening Omi sends a recap of your day.',
        '/conversations',
    ),
    (
        'search',
        'Find anything you said',
        'Search a name, a place or a topic. Omi shows the conversations where it came up.',
        '/search',
    ),
)
# Longer trials rotate these from the day after the last lesson. They open the device page.
TIPS = (
    ('What matters today?', 'Put on Omi and say your top priority out loud. Ask Omi about it tonight.'),
    ('One idea worth keeping', 'Wear Omi on your walk. Say one idea aloud, then look for it in your notes.'),
    ('A head start on tomorrow', 'Put on Omi and talk through the first step of a project you keep putting off.'),
    ('What did you decide?', 'Wear Omi today. After a decision, say what you chose and why so you can find it later.'),
    ('Try a voice note', 'Put on Omi and describe a problem in one minute. Read the summary for a fresh look.'),
    ('Save a good recommendation', 'Wear Omi today. Say the name of a book or place you want to remember.'),
    ('A question for tonight', 'Put on Omi. Say one thing you want to learn today, then ask Omi about it tonight.'),
)
TIP_NAVIGATE_TO = '/settings/device'
LESSON_COUNT = len(_LESSONS)


def roster(now: datetime) -> Mapping[str, Any]:
    """A single bounded point read per pass. The notifications job has no Stripe access.

    Empty when the rule is off, and when the roster cannot be read or is stale: then nobody gets
    a lesson, every trial owner keeps the usual reminders, and the pass says so at error level
    (a publisher that stopped is otherwise invisible).
    """
    rule = omi_flags.snapshot().rules.get(MORNING_FLAG_KEY)
    if not rule or not rule.active:
        return {}
    try:
        # Imported here: the store loads the Firestore SDK, and suites that load the job under stubs must not.
        from database import omi_flags as store

        client = store.flags_client()
        if client is None:
            return {}
        row = (
            client.collection('wear_experiments').document(MORNING_FLAG_KEY).get(timeout=3, retry=None).to_dict() or {}
        )
        age = float(now.timestamp() - row['as_of'])
        members = row['members']
    except Exception as error:
        logger.error('wear_morning roster_unavailable error_type=%s', type(error).__name__)
        _roster_fallback()
        return {}
    if 0 <= age < ROSTER_MAX_AGE_SECONDS and isinstance(members, dict):
        return cast(Mapping[str, Any], members)
    logger.error('wear_morning roster_stale age_seconds=%d max_age_seconds=%d', age, ROSTER_MAX_AGE_SECONDS)
    _roster_fallback()
    return {}


def _roster_fallback() -> None:
    record_fallback(
        component='feature_flags',
        from_mode='wear_trial_lessons',
        to_mode='usual_reminders',
        reason='other',
        outcome='degraded',
        log=logger,
    )


@dataclass(frozen=True)
class Morning:
    key: str  # the experiment this trial is measured under
    arm: str
    start: int
    end: int

    def in_trial(self, at: datetime) -> bool:
        return self.start <= at.timestamp() < min(self.end, self.start + LESSON_WINDOW_SECONDS)

    def record(self, uid: str, at: datetime, zone: str) -> bool:
        """The exposure, once per member and key, for both arms. False when PostHog did not take it."""
        # Replayed events have the same identity even after an interrupted Redis write.
        if claims.morning_assigned(uid, self.key):
            return True
        tz = pytz.timezone(zone)
        event_id = str(uuid5(NAMESPACE_URL, f'{self.key}/{uid}'))
        if not emit_product_event(
            uid=uid,
            event='$feature_flag_called',
            properties={
                '$feature_flag': self.key,
                '$feature_flag_response': self.arm,
                f'$feature/{self.key}': self.arm,
                'starter_type': 'trial',
                'assignment_day': at.astimezone(tz).date().isoformat(),
                'trial_day': trial_day(self.start, at, tz),
                '$insert_id': event_id,
            },
        ):
            return False
        claims.mark_morning_assigned(uid, self.arm, self.key)
        return True


def arm_for(member_key: str) -> str:
    """``wear-trial-morning-v1``: the bottom tenth of the SHA-256 membership keys keep usual reminders."""
    return CONTROL if int(member_key, 16) < (1 << 256) // 10 else TEST


def edu_arm_for(uid: str) -> str:
    """``wear-trial-edu-v1``: a tenth of accounts, by uid alone, keep usual reminders."""
    bucket = int(hashlib.sha256(f'{EDU_FLAG_KEY}:{uid}'.encode()).hexdigest(), 16) % 100
    return CONTROL if bucket < EDU_CONTROL_PERCENT else TEST


def member(roster: Mapping[str, Any], uid: str, user: Mapping[str, Any], at: datetime) -> Optional[Morning]:
    """This account's trial on the roster while it lasts, for at most ``LESSON_WINDOW_SECONDS``;
    None before, after, or off the roster."""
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
    if not (0 < start <= at.timestamp() < min(end, start + LESSON_WINDOW_SECONDS)):
        return None
    flag = omi_flags.resolve(MORNING_FLAG_KEY, uid)
    if not flag or not flag.enabled:
        return None
    if start < EDU_CUTOVER:
        return Morning(MORNING_FLAG_KEY, arm_for(member_key), start, end)
    return Morning(EDU_FLAG_KEY, edu_arm_for(uid), start, end)


def trial_day(start: int, at: datetime, zone: tzinfo) -> int:
    """Which trial day ``at`` falls on: 1 on the first local day whose 10:00 hour begins at or
    after the trial started, then 2, 3, ... (0 on the day a trial starts after that hour began)."""
    began = datetime.fromtimestamp(start, tz=pytz.utc).astimezone(zone)
    first = began.date() if began.hour < SEND_LOCAL_HOUR else began.date() + timedelta(days=1)
    return (at.astimezone(zone).date() - first).days + 1


def lesson_for(start: int, at: datetime, zone: str) -> Optional[Lesson]:
    """The lesson of this trial day; None on the day the trial started after the send hour began."""
    day = trial_day(start, at, pytz.timezone(zone))
    if day < 1:
        return None
    if day <= LESSON_COUNT:
        slug, title, body, navigate_to = _LESSONS[day - 1]
        return Lesson(day, slug, title, body, navigate_to)
    index = (day - LESSON_COUNT - 1) % len(TIPS)
    title, body = TIPS[index]
    return Lesson(day, f'tip_{index + 1}', title, body, TIP_NAVIGATE_TO)
