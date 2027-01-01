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

What it sends and when is read from that rule's payload every pass
(utils/other/wear_sequence_config.py): the lessons and the tips after them (id, title, body, tap
target, per-language text), the local send hour and how many days of a trial get a lesson. A field
the payload leaves out keeps its built-in value; a payload that does not read is refused whole,
the pass runs on the built-in values and counts a ``feature_flags`` fallback. The lessons a member
was sent are kept by id, so an edited list never sends one of them again.
"""

import hashlib
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo
from typing import Any, Collection, Mapping, NamedTuple, Optional, cast
from uuid import NAMESPACE_URL, uuid5

import pytz

import utils.other.wear_sequence_config as config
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
# A trial that started before this (2026-12-23 00:00 UTC) got lessons before their ids were kept:
# it is taken to have had the built-in lesson of each earlier trial day.
IDS_KEPT_FROM = 1797984000


class Lesson(NamedTuple):
    number: int  # the local trial day it is sent on, from 1
    slug: str
    title: str
    body: str
    navigate_to: str


def plan() -> config.LessonPlan:
    """What the sequence sends and when, from the Omi rule's payload; the built-in values when it
    carries none or one that does not read."""
    rule = omi_flags.snapshot().rules.get(MORNING_FLAG_KEY)
    try:
        return config.read_lessons(rule.payload if rule is not None else None)
    except config.PayloadError as problem:
        logger.error('wear_morning payload_refused field=%s', str(problem).split(':')[0])
        record_fallback(
            component='feature_flags',
            from_mode='wear_trial_lessons_payload',
            to_mode='wear_trial_lessons_built_in',
            reason='other',
            outcome='degraded',
            log=logger,
        )
        return config.BUILT_IN_LESSONS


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
    # From the rule as the pass read it: days of the trial that get a lesson, and the local send hour.
    window_days: int = config.BUILT_IN_LESSONS.window_days
    send_hour: int = config.BUILT_IN_LESSONS.send_hour_local

    def in_trial(self, at: datetime) -> bool:
        return self.start <= at.timestamp() < min(self.end, self.start + self.window_days * 86400)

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
                'trial_day': trial_day(self.start, at, tz, self.send_hour),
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


def member(
    roster: Mapping[str, Any],
    uid: str,
    user: Mapping[str, Any],
    at: datetime,
    lessons: config.LessonPlan = config.BUILT_IN_LESSONS,
) -> Optional[Morning]:
    """This account's trial on the roster while it lasts, for at most ``lessons.window_days``;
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
    if not (0 < start <= at.timestamp() < min(end, start + lessons.window_days * 86400)):
        return None
    flag = omi_flags.resolve(MORNING_FLAG_KEY, uid)
    if not flag or not flag.enabled:
        return None
    if start < EDU_CUTOVER:
        return Morning(MORNING_FLAG_KEY, arm_for(member_key), start, end, lessons.window_days, lessons.send_hour_local)
    # A closed test's rule names the winner in ``variant``, which every trial then gets.
    arm = flag.variant if flag.variant in (CONTROL, TEST) else edu_arm_for(uid)
    return Morning(EDU_FLAG_KEY, arm, start, end, lessons.window_days, lessons.send_hour_local)


def trial_day(start: int, at: datetime, zone: tzinfo, send_hour: int = config.BUILT_IN_LESSONS.send_hour_local) -> int:
    """Which trial day ``at`` falls on: 1 on the first local day whose send hour begins at or
    after the trial started, then 2, 3, ... (0 on the day a trial starts after that hour began)."""
    began = datetime.fromtimestamp(start, tz=pytz.utc).astimezone(zone)
    first = began.date() if began.hour < send_hour else began.date() + timedelta(days=1)
    return (at.astimezone(zone).date() - first).days + 1


def lessons_had(uid: str, start: int, day: int) -> Collection[str]:
    """Ids of the lessons this member was sent, on trial day ``day``."""
    had = set(claims.lessons_had(uid))
    if start < IDS_KEPT_FROM:
        had.update(lesson.id for lesson in config.BUILT_IN_LESSONS.lessons[: max(day - 1, 0)])
    return had


def todays_lesson(
    uid: str, trial: Morning, at: datetime, zone: str, lessons: config.LessonPlan, language: Any
) -> Optional[Lesson]:
    """Today's push for this member, never a lesson they were already sent."""
    day = trial_day(trial.start, at, pytz.timezone(zone), lessons.send_hour_local)
    return lesson_for(trial.start, at, zone, lessons, lessons_had(uid, trial.start, day), language)


def lesson_for(
    start: int,
    at: datetime,
    zone: str,
    lessons: config.LessonPlan = config.BUILT_IN_LESSONS,
    had: Collection[str] = (),
    language: Any = None,
) -> Optional[Lesson]:
    """The push of this trial day for a member who had the lessons ``had``, in their language
    when the rule carries it. None on the day the trial started after the send hour began, and
    when the rule lists nothing left to send."""
    day = trial_day(start, at, pytz.timezone(zone), lessons.send_hour_local)
    message = lessons.pick(day, had)
    if message is None:
        return None
    title, body = message.text(language)
    return Lesson(day, message.id, title, body, message.route)
