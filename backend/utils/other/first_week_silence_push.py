"""Experiment ``first-week-daily-silence-push``: in a new owner's first week, one push on every
day Omi heard nothing (Nik, 2026-12-12). Pre-registration: product/experiments/first-week-daily-silence-push.md.

Runs inside the notifications job (every 15 minutes). ``FIRST_WEEK_SILENCE_PUSH_MODE`` is ``off``
unless set: ``dry_run`` logs who would be due and writes nothing but its own de-dup key (no
claim, no PostHog event, no push), ``on`` runs the experiment.

Who is due, the same for both arms:

- an account whose first app sign-in (``signup_platform_at``) was at most 28 local days before
  today (the index-served way to find new owners, as the summary-ready push does), on any plan;
- its first proven Omi-pendant conversation, oldest first: a pendant's source, and the phone app
  itself relayed the capture as a pendant's (the conversation carries the app's platform, or
  every recording the server cut it from does), the proof the 24 h silent-device push asks for;
- today is day 1 to 7 after the local day that conversation ended on. Day 0 (the same local
  day) and day 8 on are never due; neither is a 7th day once the account has had 6;
- no conversation of the account, of any source, ended in the previous 24 hours;
- no capture reached the server without a conversation (``notification_db.capture_since``): no
  offline upload arrived and no capture socket opened in the previous 24 hours, and no upload since
  the newest conversation is still unfinished. Such an owner had the pendant connected but got no
  conversation (parked or late audio), so is not told to put it on: no due moment in either arm,
  and the 24 to 72 h push applies as today (``handles`` does not claim the account);
- it is the 10:00 hour of the account's stored time zone (outside the 22:00 to 08:00 quiet
  hours); an account with no usable time zone is never due;
- notifications are on, the account is not being deleted and it has a push token.

The parts that hold all local day (sign-in window, first pendant conversation, day, the 6) are
``week_refusal``, which ``handles`` asks too. Just before the due moment is taken the account and
its newest conversation are read again and its notification setting, local hour, day and silence
are judged on the pass's clock at that moment; the clock is read again after the Redis claims and
once more by the transport right before FCM.

Arms. Enrollment is the Omi flag store rule ``FLAG_KEY`` (absent, inactive or 0% enrolls nobody),
and the arm is a separate hash of the uid, half each, the mechanism of
``utils.yearly_switch_price_test``. ``control`` gets no new push and keeps the 24 to 72 h
silent-device push as today. ``test`` gets this push, and the 24 to 72 h one is held back only on
a day this pass serves the account (``handles``) and for 7 days after each push it sends. A due
moment of either arm takes the same claims, is recorded in PostHog as the exposure
(``$feature_flag_called``, with ``due_index`` and ``first_due``) before anything is sent, and is
counted in ``omi_first_week_silence_push_due_total{arm}`` once PostHog took it. No exposure, no push.

At most one due moment per account per local day (Redis claim, 20 hours), ``MAX_PER_WEEK`` per
account, and ``MAX_DUE_PER_DAY`` per UTC day across both arms. Claims are taken before the send
and never refunded.

Outcomes, reported by every live pass for every exposed account (a Redis index of them, whenever
its first week was), each read a day after its window closes so late rows (offline uploads) count
in both arms: for the 24 hours after each due moment, whether a visible conversation started,
whether any row did (a hidden v3 recording row included) and whether the read was cut (``First
Week Silence Day Recorded``, with the due moment's ``due_index`` and ``first_due``); from local
day 16, the number of days 1 to 14 with a conversation (``First Week Recording Days``).

Measuring it: every send adds one to ``omi_first_week_silence_push_sent_total`` and logs
``first_week_silence_push sent uid=... day=...``; a control due moment logs ``would_send ...
arm=control``; every pass logs ``first_week_silence_push pass ... due=... sent=...``.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
from collections import Counter
from datetime import datetime, timedelta, timezone
from time import monotonic
from typing import Any, List, Mapping, Optional, Sequence, Tuple

import pytz
from prometheus_client import REGISTRY, Counter as PrometheusCounter

import database.first_week_silence_push_claims as claims
import database.notifications as notification_db
import database.silent_device_push_claims as silent_claims
import database.summary_ready_push as summary_db
from database.account_deletion_marker import account_deletion_blocks_user_work
import utils.other.retention_push_config as push_config
import utils.other.retention_push_rule as push_rule
from utils import mass_sends, omi_flags
from utils.executors import db_executor, run_blocking
from utils.notification_dispatch import NotificationIntent, NotificationKind, dispatch_notification
from utils.product_telemetry import emit_product_event, get_server_posthog_client

logger = logging.getLogger(__name__)

MODE_ENV = 'FIRST_WEEK_SILENCE_PUSH_MODE'
MODE_OFF, MODE_DRY_RUN, MODE_ON = 'off', 'dry_run', 'on'

FLAG_KEY = 'first-week-daily-silence-push'
# Salt for the arm hash, distinct from the rollout hash (``omi_flags`` buckets on ``FLAG_KEY``),
# so a rollout change never moves an account between arms.
ARM_HASH_KEY = 'first-week-daily-silence-push-arm'
CONTROL, TEST = 'control', 'test'
ARMS = (CONTROL, TEST)

EXPOSURE_EVENT = '$feature_flag_called'
DAY_RECORDED_EVENT = 'First Week Silence Day Recorded'
RECORDING_DAYS_EVENT = 'First Week Recording Days'
FEATURE_PROPERTY = f'$feature/{FLAG_KEY}'

# Local days after the day of the first app sign-in during which the pass reads the account.
LOOKBACK_DAYS = 28
# The read goes one day further back: the window is counted in the account's local days.
_SIGNUP_READ_WINDOW = timedelta(days=LOOKBACK_DAYS + 1)
MAX_SIGNUPS_PER_PASS = 20000
FIRST_DAY, LAST_DAY = 1, 7
# One fewer than the days of the week: a week of pure silence still leaves one day without a push.
MAX_PER_WEEK = 6
# The day-14 outcome counts days 1 to 14 and is reported from day 15.
FOLLOW_DAYS = 14
SILENT_AFTER = timedelta(hours=24)
OUTCOME_AFTER = timedelta(hours=24)
# Each outcome is read this long after its window closes, so a row that lands late (an offline
# upload, up to a day after its audio) is counted the same in both arms.
OUTCOME_READ_DELAY = timedelta(hours=24)
# At most this many rows read whole for a due moment's 24 h outcome; the read stops at the first
# visible conversation.
OUTCOME_SEEN_ROWS = 500
# Exposed accounts whose outcomes one pass may report, and when to try again after PostHog did not take one.
MAX_OUTCOME_ACCOUNTS_PER_PASS = 200
OUTCOME_RETRY = timedelta(hours=1)

# The 24 to 72 h silent-device push's gap (silent_device_push.MIN_GAP; tests pin the two). A
# test-arm push starts it, so that push never follows one of these within 7 days (day 8 included).
OLD_PUSH_GAP = timedelta(days=7)
# Another wear push started that gap this recently: it went today, so this one does not.
OTHER_PUSH_TODAY = timedelta(hours=20)

# Hard ceiling on due moments per UTC day, both arms together, so about half of it is pushes.
# Several times the flow the prod read on 2026-12-12 found (see the PR); it only binds when
# something is wrong, such as a capture outage that makes every new owner look silent.
# The built-in values: what the push says unless the payload of ``FLAG_KEY`` says otherwise
# (title, body, tap target, this cap, text in other languages; utils/other/retention_push_config.py).
BUILT_IN = push_config.BUILT_IN_FIRST_WEEK
PUSH_NAME = 'first_week_silence_push'
MAX_DUE_PER_DAY = BUILT_IN.daily_cap

# The 24 h silent-device push's hour and quiet hours (tests pin the two modules together).
SEND_LOCAL_HOUR = 10
QUIET_HOURS_START, QUIET_HOURS_END = 22, 8
assert QUIET_HOURS_END <= SEND_LOCAL_HOUR < QUIET_HOURS_START

PUSH_TITLE = BUILT_IN.title
PUSH_BODY = BUILT_IN.body
# The 24 h silent-device push's tap target: the device page.
PUSH_DATA = {'type': 'silent_device', 'navigate_to': BUILT_IN.route}

# Oldest rows read to find the first pendant conversation, and how many of them may cost the
# per-recording proof reads. Too few only leaves an account out, never pushes a wrong one.
_FIRST_ROWS = 100
_MAX_PROOF_ROWS = 5
# Rows read for the day-14 outcome: fourteen days of conversations and hidden recording rows.
_FOLLOW_ROWS = 1000

# Same budget discipline as the silent-device pass: the job's task timeout is shared with the
# daily recap.
PASS_BUDGET_SECONDS = 60.0
PASS_TIMEOUT_SECONDS = PASS_BUDGET_SECONDS + 30.0
_CLAIM_GRACE_SECONDS = 20.0
assert PASS_BUDGET_SECONDS + _CLAIM_GRACE_SECONDS < PASS_TIMEOUT_SECONDS
_BATCH_SIZE = 8

SENT, WOULD_SEND, NOT_DELIVERED, DAILY_CAP = 'sent', 'would_send', 'not_delivered', 'daily_cap'
# A control account at its due moment: counted and recorded, nothing sent.
CONTROL_DUE = 'control_would_send'
# A dry run counts an account's due moment once per local day.
WOULD_SEND_REPEAT = 'would_send_repeat'
PAST_CUTOFF = 'past_cutoff'
# PostHog did not take the exposure: the claims are spent and nothing is sent, in either arm.
EXPOSURE_NOT_ACCEPTED = 'exposure_not_accepted'
PAST_WINDOW = 'past_window'
# Outcomes that are a due moment.
# Refusals of an account whose audio reached the server without a conversation, by record
# (``notification_db.capture_since``); the pass line sums them as connected_no_conversation.
CONNECTED_PREFIX = 'connected_'
OTHER_PUSH_SENT_TODAY = 'silence_push_today'
_DUE_OUTCOMES = frozenset({SENT, WOULD_SEND, NOT_DELIVERED, CONTROL_DUE, OTHER_PUSH_SENT_TODAY})
# Outcomes that used up one of the day's due moments.
_SPENDS_A_SLOT = _DUE_OUTCOMES | {EXPOSURE_NOT_ACCEPTED}


def _counter(name: str, documentation: str, labels: Tuple[str, ...] = ()) -> PrometheusCounter:
    try:
        return PrometheusCounter(name, documentation, labels)
    except ValueError:
        # Fresh-module test imports share the default registry (see daily_summary_metrics).
        return getattr(REGISTRY, '_names_to_collectors')[name]


SENT_TOTAL = _counter(
    'omi_first_week_silence_push_sent_total',
    'First-week silence pushes delivered to at least one of the owner\'s devices.',
)
DUE_TOTAL = _counter(
    'omi_first_week_silence_push_due_total',
    'Due moments of the first-week silence push experiment whose exposure PostHog took, by arm.',
    ('arm',),
)
EXPOSURE_NOT_ACCEPTED_TOTAL = _counter(
    'omi_first_week_silence_push_exposure_not_accepted_total',
    'Due moments of the first-week silence push experiment whose exposure PostHog did not take, so nothing was sent.',
    ('arm',),
)


def mode() -> str:
    """off unless the env names dry_run or on; anything unreadable is off."""
    value = os.getenv(MODE_ENV, MODE_OFF).strip().lower()
    return value if value in (MODE_DRY_RUN, MODE_ON) else MODE_OFF


def runnable() -> bool:
    """Whether a live pass takes due moments at all: the switch is on and PostHog can record exposures."""
    return mode() == MODE_ON and get_server_posthog_client(EXPOSURE_EVENT) is not None


def arm_for(uid: str) -> str:
    """One of ``ARMS``, half each, from a hash of the uid alone."""
    index = int(omi_flags.rollout_hash(ARM_HASH_KEY, uid) * len(ARMS))
    return ARMS[min(index, len(ARMS) - 1)]


def arm(uid: str) -> Optional[str]:
    """This uid's arm, or None when the experiment does not enroll it (no rule, or no flag store bound)."""
    rule = omi_flags.resolve(FLAG_KEY, uid)
    if rule is None or not rule.enabled:
        return None
    return arm_for(uid)


def _zone(time_zone: Any) -> Optional[pytz.BaseTzInfo]:
    if not isinstance(time_zone, str) or not time_zone:
        return None
    try:
        return pytz.timezone(time_zone)
    except pytz.UnknownTimeZoneError:
        return None


def day_number(first_ended_at: datetime, now: datetime, zone: pytz.BaseTzInfo) -> int:
    """Local days since the day the first pendant conversation ended on: 0 that day, 1 the next."""
    return (now.astimezone(zone).date() - first_ended_at.astimezone(zone).date()).days


def _follow_end(first_ended_at: datetime, zone: pytz.BaseTzInfo) -> datetime:
    """The start of local day ``FOLLOW_DAYS + 1``, from which the day-14 outcome is reported."""
    day = first_ended_at.astimezone(zone).date() + timedelta(days=FOLLOW_DAYS + 1)
    return zone.localize(datetime(day.year, day.month, day.day))


def in_lookback(user: Mapping[str, Any], now: datetime, zone: pytz.BaseTzInfo) -> bool:
    """Whether the pass reads this account today: its first app sign-in was at most ``LOOKBACK_DAYS``
    local days before today. Counted in local days, so the answer holds all local day."""
    signup = user.get('signup_platform_at')
    if not isinstance(signup, datetime):
        return False
    return (now.astimezone(zone).date() - signup.astimezone(zone).date()).days <= LOOKBACK_DAYS


def hour_refusal(user: Mapping[str, Any], now: datetime) -> Optional[str]:
    """Why the pass does not look at this account now, from its time zone alone; None in its 10:00 hour."""
    zone = _zone(user.get('time_zone'))
    if zone is None:
        return 'time_zone_unknown'
    if now.astimezone(zone).hour != SEND_LOCAL_HOUR:
        return 'not_send_hour'
    return None


def due_refusal(
    user: Mapping[str, Any],
    first_ended_at: datetime,
    newest: Optional[notification_db.NewestConversation],
    now: datetime,
) -> Optional[str]:
    """Why this account is not due now; None when it is. The same answer for both arms."""
    refusal = hour_refusal(user, now)
    zone = _zone(user.get('time_zone'))
    if refusal is not None or zone is None:
        return refusal or 'time_zone_unknown'
    day = day_number(first_ended_at, now, zone)
    if day < FIRST_DAY:
        return 'first_day'
    if day > LAST_DAY:
        return 'after_first_week'
    if newest is None:
        return 'no_conversation'
    if now - newest.last_activity_at < SILENT_AFTER:
        return 'recorded_recently'
    if user.get('notifications_enabled') is False:
        return 'notifications_off'
    return None


def first_pendant_conversation(uid: str) -> Optional[notification_db.DatedConversation]:
    """The account's oldest conversation proven to be an Omi pendant's; None when it has none."""
    proof_rows = 0
    for row in notification_db.get_conversations_from(uid, None, _FIRST_ROWS):
        if row.source not in notification_db.OMI_DEVICE_SOURCES:
            continue
        if row.client_platform in notification_db.PHONE_APP_PLATFORMS:
            return row
        if proof_rows >= _MAX_PROOF_ROWS:
            continue
        proof_rows += 1
        proven = [notification_db.recording_relayed_by_phone_app(uid, rid) for rid in row.recording_ids]
        if proven and all(proven):
            return row
    return None


def week_refusal(
    uid: str, user: Mapping[str, Any], now: datetime
) -> Tuple[Optional[str], Optional[notification_db.DatedConversation]]:
    """Why the pass takes no due moment for this account today, from what holds all local day: its
    sign-in window, its first pendant conversation, the day of its week, the 6 it may have. None
    (with that conversation) when it may. The pass and ``handles`` both ask this."""
    zone = _zone(user.get('time_zone'))
    if zone is None:
        return 'time_zone_unknown', None
    if not in_lookback(user, now, zone):
        return 'outside_lookback', None
    first = first_pendant_conversation(uid)
    if first is None:
        return 'no_pendant_conversation', None
    day = day_number(first.last_activity_at, now, zone)
    if day > FOLLOW_DAYS:
        return PAST_WINDOW, first
    if day > LAST_DAY:
        return 'after_first_week', first
    if day < FIRST_DAY:
        return 'first_day', first
    if claims.account_count(uid) >= MAX_PER_WEEK:
        return 'week_cap', first
    return None, first


def handles(uid: str, now: datetime) -> bool:
    """Whether this rule serves the account today, so the 24 to 72 h silent-device push must not go.

    True for an enrolled test-arm account that a live pass will read today and may take a due
    moment for: the pass can run, the day's cap has room and ``week_refusal`` has nothing against
    it (the 10:00 hour, silence, notifications, tokens and deletion are the 24 to 72 h pass's own
    checks too), or the pass already took today's. A failed read raises: the caller sends
    nothing rather than risk both pushes.
    """
    if not runnable() or arm(uid) != TEST:
        return False
    if claims.claimed_today(uid):
        return True
    if claims.daily_count(_utc_day(now)) >= push_rule.plan(FLAG_KEY, PUSH_NAME).daily_cap:
        return False
    user = summary_db.get_summary_ready_user(uid)
    if user is None:
        return False
    refusal, _first = week_refusal(uid, user, now)
    if refusal is not None:
        return False
    newest = notification_db.get_newest_conversation(uid)
    return newest is None or connected_refusal(uid, newest, now) is None


def connected_refusal(uid: str, newest: notification_db.NewestConversation, now: datetime) -> Optional[str]:
    """``connected_<record>`` when audio reached the server since the newest conversation ended but
    no conversation came of it (``notification_db.capture_since``); None when nothing did."""
    capture = notification_db.capture_since(uid, newest.last_activity_at, now - SILENT_AFTER, now)
    return None if capture is None else CONNECTED_PREFIX + capture


class _PassClock:
    """The pass's own clock: ``now`` at its start plus the time since, and its cutoff for taking a push."""

    def __init__(self, now: datetime, started: float) -> None:
        # What the push says, as its rule read at the start of the pass.
        self.plan = BUILT_IN
        self._now = now
        self._started = started
        self._claim_until = started + PASS_BUDGET_SECONDS + _CLAIM_GRACE_SECONDS

    def admission_time(self) -> Optional[datetime]:
        """The time to judge a push by, right now; None once the pass is past its cutoff."""
        at = monotonic()
        if at >= self._claim_until:
            return None
        return self._now + timedelta(seconds=at - self._started)


def _utc_day(at: datetime) -> str:
    return at.astimezone(timezone.utc).strftime('%Y-%m-%d')


def _emit(uid: str, event: str, arm_name: str, properties: Mapping[str, Any]) -> bool:
    return emit_product_event(uid=uid, event=event, properties={FEATURE_PROPERTY: arm_name, **properties})


def _report_account_outcomes(uid: str, now: datetime) -> str:
    """Report what has come of age for one exposed account, then say when to look again. Returns the outcome."""
    follow = claims.follow(uid)
    zone = _zone(follow.time_zone) if follow is not None else None
    if follow is None or zone is None:
        # Expired after 30 days, or unreadable: nothing left to count from.
        claims.drop_outcomes(uid)
        return 'outcomes_unreadable'
    first_ended = datetime.fromtimestamp(follow.first_ended_epoch, tz=timezone.utc)
    now_epoch = int(now.timestamp())
    retry = False
    for due_epoch, due in sorted(claims.pending_dues(uid).items()):
        due_at = datetime.fromtimestamp(due_epoch, tz=timezone.utc)
        if now - due_at < OUTCOME_AFTER + OUTCOME_READ_DELAY:
            continue
        # Read until the first visible conversation; any row, a hidden v3 recording row included, is recorded.
        read, visible = 0, False
        for row in notification_db.iter_conversations_seen(uid, due_at, due_at + OUTCOME_AFTER, OUTCOME_SEEN_ROWS):
            read += 1
            if row.visible:
                visible = True
                break
        if not claims.take_due(uid, due_epoch):
            continue
        day = due.day if due.day is not None else day_number(first_ended, due_at, zone)
        properties = {
            'visible_conversation_within_24h': visible,
            'recorded_within_24h': read > 0,
            'rows_truncated': not visible and read >= OUTCOME_SEEN_ROWS,
            'day': day,
            'due_index': due.due_index,
            'first_due': due.due_index == 1,
        }
        if not _emit(uid, DAY_RECORDED_EVENT, due.arm, properties):
            # Not taken: put it back for a later pass.
            claims.record_due(uid, due_epoch, due.arm, due.due_index or 0, day)
            retry = True
    settled = claims.account_settled(uid)
    if not settled and now >= _follow_end(first_ended, zone) + OUTCOME_READ_DELAY:
        first_created = datetime.fromtimestamp(follow.first_created_epoch, tz=timezone.utc)
        rows = notification_db.get_conversations_from(uid, first_created, _FOLLOW_ROWS)
        settled = True
        if claims.settle_account(uid):
            days = {day_number(first_ended, row.created_at, zone) for row in rows}
            properties = {
                'days_with_conversation': len([d for d in days if FIRST_DAY <= d <= FOLLOW_DAYS]),
                'rows_truncated': len(rows) >= _FOLLOW_ROWS,
            }
            if not _emit(uid, RECORDING_DAYS_EVENT, arm_for(uid), properties):
                claims.unsettle_account(uid)
                settled, retry = False, True
    pending = claims.pending_dues(uid)
    if settled and not pending:
        claims.drop_outcomes(uid)
        return 'outcomes_reported'
    next_at = min(
        [epoch + int((OUTCOME_AFTER + OUTCOME_READ_DELAY).total_seconds()) for epoch in pending]
        + ([] if settled else [int((_follow_end(first_ended, zone) + OUTCOME_READ_DELAY).timestamp())])
    )
    if retry or next_at <= now_epoch:
        next_at = max(next_at, now_epoch + int(OUTCOME_RETRY.total_seconds()))
    claims.schedule_outcomes(uid, next_at)
    return 'outcomes_pending'


async def _report_outcomes(now: datetime, started: float, deadline: float, outcomes: Counter[str]) -> None:
    """Every exposed account whose next outcome is due, whenever its first week was, up to the pass's budget."""
    at = now + timedelta(seconds=monotonic() - started)
    uids = await run_blocking(db_executor, claims.outcomes_due, int(at.timestamp()), MAX_OUTCOME_ACCOUNTS_PER_PASS)
    start = 0
    while start < len(uids):
        if monotonic() >= deadline:
            # Still in the index: a later pass reports them.
            outcomes['outcomes_deferred'] += len(uids) - start
            break
        batch = uids[start : start + _BATCH_SIZE]
        start += len(batch)
        results = await asyncio.gather(
            *[run_blocking(db_executor, _report_account_outcomes, uid, at) for uid in batch], return_exceptions=True
        )
        for uid, result in zip(batch, results):
            if isinstance(result, BaseException):
                logger.error('first_week_silence_push outcome_failed uid=%s error_type=%s', uid, type(result).__name__)
                outcomes['outcome_error'] += 1
            else:
                outcomes[result] += 1


def _consider(uid: str, user: Mapping[str, Any], now: datetime, dry_run: bool, clock: _PassClock) -> str:
    """Decide and act for one account in its 10:00 hour. Returns the outcome."""
    enrolled = arm(uid)
    if enrolled is None and not dry_run:
        return 'not_enrolled'
    # A dry run sizes the whole population, so it names the arm an account would be in.
    arm_name = enrolled or arm_for(uid)
    if not dry_run and claims.account_settled(uid):
        return 'settled'
    refusal, first = week_refusal(uid, user, now)
    if refusal == PAST_WINDOW and not dry_run and claims.exposure_count(uid) == 0:
        # Never due by day 15: nothing to report and nothing to read again.
        claims.settle_account(uid)
    if refusal is not None or first is None:
        return refusal or 'no_pendant_conversation'
    newest = notification_db.get_newest_conversation(uid)
    refusal = due_refusal(user, first.last_activity_at, newest, now)
    if refusal is None and newest is not None:
        refusal = connected_refusal(uid, newest, now)
    if refusal is not None:
        return refusal
    if account_deletion_blocks_user_work(uid):
        return 'account_deletion'
    legacy_token = user.get('fcm_token')
    tokens = notification_db.get_all_tokens(
        uid, legacy_token=str(legacy_token) if legacy_token else None, user_document_loaded=True
    )
    if not tokens:
        return 'no_push_token'
    if claims.claimed_today(uid):
        return 'already_today'
    # Admission. The reads above can be a minute old, so the account and its newest conversation
    # are read again and everything is judged on the clock after those reads: the pass must still
    # be inside its cutoff.
    fresh = summary_db.get_summary_ready_user(uid) or {}
    newest = notification_db.get_newest_conversation(uid)
    at = clock.admission_time()
    if at is None:
        return PAST_CUTOFF
    refusal = due_refusal(fresh, first.last_activity_at, newest, at)
    fresh_zone = _zone(fresh.get('time_zone'))
    if refusal is not None or fresh_zone is None:
        return refusal or 'time_zone_unknown'
    day = day_number(first.last_activity_at, at, fresh_zone)
    if dry_run:
        # Counted once per local day, however many ticks of its 10:00 hour reach it.
        if not claims.dry_run_count_once(uid, at.astimezone(fresh_zone).date().isoformat()):
            return WOULD_SEND_REPEAT
        logger.info(
            'first_week_silence_push dry_run would_send uid=%s day=%d arm=%s enrolled=%s time_zone=%s',
            uid,
            day,
            arm_name,
            enrolled is not None,
            fresh.get('time_zone'),
        )
        return WOULD_SEND
    # Both arms take the same claims in the same order, so neither the cap nor a claim can
    # leave one arm's due moments out and not the other's. The day's slot comes first: an
    # account the cap leaves out keeps its own claims free.
    utc_day = _utc_day(at)
    if not claims.reserve_daily_slot(utc_day, clock.plan.daily_cap):
        return DAILY_CAP
    if not claims.claim_today(uid):
        return 'already_today'
    if not claims.reserve_account_slot(uid, MAX_PER_WEEK):
        return 'week_cap'
    # Redis can be slow too. If the cutoff, the UTC date or the 10:00 hour passed while the
    # claims were taken, this is no due moment; the claims stay spent.
    time_zone = str(fresh.get('time_zone'))

    def still_admitted() -> bool:
        last = clock.admission_time()
        return last is not None and _utc_day(last) == utc_day and hour_refusal({'time_zone': time_zone}, last) is None

    if not still_admitted():
        return PAST_CUTOFF
    # The due moment, identical for both arms. Its 24 h outcome is owed from here, and PostHog
    # gets the exposure before anything is sent; one it does not take sends nothing, in either arm.
    # ``due_index`` counts the exposures PostHog took, so ``first_due`` marks the account's first
    # one, which nothing of either arm came before.
    due_epoch = int(at.timestamp())
    due_index = claims.exposure_count(uid) + 1
    claims.record_due(uid, due_epoch, arm_name, due_index, day)
    exposure = {
        '$feature_flag': FLAG_KEY,
        '$feature_flag_response': arm_name,
        'day': day,
        'due_index': due_index,
        'first_due': due_index == 1,
    }
    if not _emit(uid, EXPOSURE_EVENT, arm_name, exposure):
        claims.take_due(uid, due_epoch)
        EXPOSURE_NOT_ACCEPTED_TOTAL.labels(arm=arm_name).inc()
        logger.error('first_week_silence_push exposure_not_accepted uid=%s day=%d arm=%s', uid, day, arm_name)
        return EXPOSURE_NOT_ACCEPTED
    follow = claims.Follow(int(first.last_activity_at.timestamp()), int(first.created_at.timestamp()), time_zone)
    claims.record_exposure(uid, follow, due_epoch + int((OUTCOME_AFTER + OUTCOME_READ_DELAY).total_seconds()))
    DUE_TOTAL.labels(arm=arm_name).inc()
    if arm_name != TEST:
        logger.info('first_week_silence_push would_send uid=%s day=%d arm=%s', uid, day, arm_name)
        return CONTROL_DUE
    # One wear push of any kind per local day. The passes before this one hold theirs back on a
    # day this rule serves (``handles``), which they can only ask in this rule's own hour: a
    # trial lesson or a reactivation step whose rule sends it in an earlier hour has gone already.
    if silent_claims.claimed_within(uid, int(OLD_PUSH_GAP.total_seconds()), int(OTHER_PUSH_TODAY.total_seconds())):
        logger.info('first_week_silence_push not_sent uid=%s reason=silence_push_today', uid)
        return OTHER_PUSH_SENT_TODAY
    # The 24 to 72 h push counts this one: none of those for 7 days from now. Taken before the
    # send and never refunded, like the claims above.
    silent_claims.hold_account(uid, int(OLD_PUSH_GAP.total_seconds()))
    # The dispatcher reads the deletion marker and the tokens itself; it asks once more after
    # them, right before FCM.
    declined: list[bool] = []

    def before_send() -> bool:
        admitted = still_admitted()
        if not admitted:
            declined.append(True)
        return admitted

    title, body = clock.plan.text(fresh.get('language'))
    outcome = dispatch_notification(
        NotificationIntent(
            user_id=uid,
            title=title,
            body=body,
            source='first_week_silence_push',
            kind=NotificationKind.SILENT_DEVICE,
            data={'type': 'silent_device', 'navigate_to': clock.plan.route},
            before_send=before_send,
        )
    )
    if declined:
        return PAST_CUTOFF
    if not outcome.delivered:
        return NOT_DELIVERED
    SENT_TOTAL.inc()
    logger.info('first_week_silence_push sent uid=%s day=%d', uid, day)
    return SENT


def _tick_order(uid: str, now: datetime) -> str:
    """A fresh order every tick, so a pass that runs out of budget does not leave the same accounts out."""
    tick = now - timedelta(minutes=now.minute % 15, seconds=now.second, microseconds=now.microsecond)
    return hashlib.sha256(f'{uid}:{tick.isoformat()}'.encode()).hexdigest()


async def run_first_week_silence_push(now: Optional[datetime] = None) -> Optional[Counter[str]]:
    """One pass over recently signed-up accounts in their 10:00 hour, then the outcomes that are due.
    None when the switch is off."""
    current_mode = mode()
    if current_mode == MODE_OFF:
        return None
    dry_run = current_mode != MODE_ON
    now = now if now is not None else datetime.now(timezone.utc)
    started = monotonic()
    deadline = started + PASS_BUDGET_SECONDS
    clock = _PassClock(now, started)
    outcomes: Counter[str] = Counter()
    if not dry_run and not runnable():
        # An experiment whose exposures cannot be recorded is not run at all.
        logger.error('first_week_silence_push pass mode=%s skipped reason=posthog_unconfigured', current_mode)
        outcomes['posthog_unconfigured'] = 1
        return outcomes
    day = _utc_day(now)
    users: Sequence[Tuple[str, Mapping[str, Any]]] = []
    in_hour: List[Tuple[str, Mapping[str, Any]]] = []
    plan = clock.plan = await run_blocking(db_executor, push_rule.plan, FLAG_KEY, PUSH_NAME, logger)
    # What this pass says, and whether the rule's payload or the built-in values said so.
    logger.info(
        'first_week_silence_push config %s daily_cap=%d languages=%d',
        push_rule.config_line(FLAG_KEY, plan),
        plan.daily_cap,
        len(plan.texts),
    )
    # A Redis error here ends the pass: no confirmed room under the cap, no push.
    room = plan.daily_cap - await run_blocking(db_executor, claims.daily_count, day)
    if room <= 0:
        logger.info('first_week_silence_push pass mode=%s skipped reason=daily_cap day=%s', current_mode, day)
        outcomes['daily_cap_reached'] = 1
    else:
        users = await run_blocking(
            db_executor, summary_db.get_recent_signups, now - _SIGNUP_READ_WINDOW, MAX_SIGNUPS_PER_PASS
        )
        if len(users) >= MAX_SIGNUPS_PER_PASS:
            # Newest first, so the oldest signups are the ones left out: raise the ceiling.
            logger.error('first_week_silence_push signups_truncated limit=%d', MAX_SIGNUPS_PER_PASS)
        for uid, user in users:
            refusal = hour_refusal(user, now)
            if refusal is None:
                in_hour.append((uid, user))
            else:
                outcomes[refusal] += 1
        if in_hour:
            skip = await run_blocking(db_executor, mass_sends.skips)
            if left_out := sum(skip(uid) for uid, _user in in_hour):
                outcomes['mass_send_skipped'] = left_out
            in_hour = [(uid, user) for uid, user in in_hour if not skip(uid)]
        in_hour.sort(key=lambda item: _tick_order(item[0], now))
    start = 0
    while start < len(in_hour):
        at = monotonic()
        today = _utc_day(now + timedelta(seconds=at - started))
        if today != day:
            # The pass crossed UTC midnight: the room left is the new day's.
            day = today
            room = plan.daily_cap - await run_blocking(db_executor, claims.daily_count, day)
        if room <= 0:
            # Still in their week at their next 10:00, when the cap has room again.
            outcomes[DAILY_CAP] += len(in_hour) - start
            break
        if at >= deadline:
            # The accounts left are picked up by the next tick of the same local hour.
            outcomes['deferred_budget'] += len(in_hour) - start
            break
        # Never more accounts in flight than due moments left today, so a dry run stops at the
        # cap exactly as a live pass does.
        batch = in_hour[start : start + min(_BATCH_SIZE, room)]
        start += len(batch)
        results = await asyncio.gather(
            *[run_blocking(db_executor, _consider, uid, user, now, dry_run, clock) for uid, user in batch],
            return_exceptions=True,
        )
        for (uid, _user), result in zip(batch, results):
            if isinstance(result, BaseException):
                logger.error('first_week_silence_push failed uid=%s error_type=%s', uid, type(result).__name__)
                outcomes['error'] += 1
                continue
            outcomes[result] += 1
            if result == DAILY_CAP:
                room = 0
            elif result in _SPENDS_A_SLOT:
                room -= 1
    if not dry_run:
        await _report_outcomes(now, started, deadline, outcomes)
    logger.info(
        'first_week_silence_push pass mode=%s signups=%d in_hour=%d due=%d connected_no_conversation=%d sent=%d '
        'duration_s=%.1f outcomes=%s',
        current_mode,
        len(users),
        len(in_hour),
        sum(outcomes[name] for name in _DUE_OUTCOMES),
        sum(count for name, count in outcomes.items() if name.startswith(CONNECTED_PREFIX)),
        outcomes[SENT],
        monotonic() - started,
        dict(sorted(outcomes.items())),
    )
    return outcomes


async def run_first_week_silence_pass(run_locked: bool) -> bool:
    """The job's entry: no pass without the job's run lock, off reads nothing, and neither a
    failure nor a hang escapes (the pass is given up at its timeout). True when it timed out: its
    workers may still be busy, so the job runs no later pass that tick."""
    if not run_locked or mode() == MODE_OFF:
        return False
    try:
        await asyncio.wait_for(run_first_week_silence_push(), timeout=PASS_TIMEOUT_SECONDS)
    except Exception as error:
        logger.error('first_week_silence_push pass failed error_type=%s', type(error).__name__)
        return isinstance(error, TimeoutError)
    return False
