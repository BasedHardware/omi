"""One push to a paying Omi owner whose Omi has recorded nothing for 24 hours.

Runs inside the notifications job (every 15 minutes). ``SILENT_DEVICE_PUSH_MODE`` is ``off``
unless set: ``dry_run`` logs who would get the push and writes nothing, ``on`` sends it. That env
var is the hard switch. The Omi rule ``silent-device-push`` is the normal one (inactive is off,
variant ``dry_run`` a dry run) and its payload carries what the push says and when: the two
titles, the body, the tap target, the send hour, the daily cap and the hours of silence, with text
in other languages (utils/other/retention_push_config.py). The values named below are the
built-in ones, used for any field the payload leaves out, for a payload that does not read (said
at error level and counted as a ``feature_flags`` fallback) and when no rule was written.

The app's Home row for a quiet payer (app/lib/pages/home/widgets/quiet_payer_row.dart) decides on
the phone, from its saved pairing and its loaded list. The server has neither, so this is the
server form of the same trigger:

- a paid plan that is active, renewing and inside its period. A trial is stored that way; a
  past_due or cancelled subscription is stored as Basic; a subscription set to end, prepaid
  ones included, is left alone;
- the account's newest conversation, of any source, ended 24 to 72 hours ago (its end, not its
  start): the silence crossed 24 hours within the last two days. An Omi that went quiet before
  that is never pushed, so the first day the switch is on reaches two days of newly silent
  owners, not everyone who ever stopped;
- that newest conversation is an Omi pendant's. An owner whose last recording was the phone's
  own microphone, the desktop app or another device gets nothing, however recent their last
  pendant recording is;
- no audio reached the server since that conversation ended without becoming one
  (``notification_db.capture_since``): the push says Omi heard nothing;
- the phone app itself relayed that capture as a pendant's: the conversation carries the app's
  platform, or, when the server cut it from uploaded audio, the recording it was cut from does.
  The server keeps no pairing record, and a client that names no source is tagged as a pendant
  by default, so the source alone is not proof of a paired Omi. An unproven one gets nothing.

The trial education sequence (wear_morning.py) uses this same pass and dispatch. A trial owner
on its roster gets one lesson every trial morning in place of this push, silent or not, outside
this push's daily cap; its control arm keeps this push. After the trial the owner is an ordinary
account here.

Everything above is read at the start of the pass. Just before the push is taken, the account
is read again and its plan, period, cancellation, notification setting, local hour and silence
are judged on the pass's clock at that moment; a worker that gets there after the pass's cutoff
takes nothing; and the clock is read once more between the claim and the send.

An account the first-week experiment (utils/other/first_week_silence_push.py) holds in its test
arm gets nothing from this pass on a day that rule serves it (``first_week.handles``), and every
push that rule sends starts this push's 7-day gap. The skip-day experiment
(utils/other/skip_day_silence_push.py) does the same for its test arm (``skip_day.handles``).

At most one push per silent spell and per 7 days: one Redis claim that lasts 7 days, longer than
the spell's window. At most ``MAX_SENDS_PER_DAY`` accounts per UTC day, counted in Redis against
the UTC date at the moment the push is taken (an account's push goes to every phone it is signed
in on); an account the cap leaves out is still in its window at its next 10:00. It goes out in
the 10:00 hour of the account's stored time zone, outside the 22:00 to 08:00 quiet hours
utils/proactivity.py keeps; an account with no usable time zone gets nothing. Tapping it opens
the device page the Home row's Check opens.

Measuring it: every send adds one to ``omi_silent_device_push_sent_total`` and logs
``silent_device_push sent uid=... silent_hours=...``; a dry run logs the same accounts as
``would_send`` and sends nothing, which is the baseline to compare against.
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections import Counter
from datetime import datetime, timedelta, timezone
from time import monotonic
from typing import Any, List, Mapping, Optional, Tuple

import pytz
from prometheus_client import REGISTRY, Counter as PrometheusCounter

import database.notifications as notification_db
import database.silent_device_push_claims as claims
import utils.other.first_week_silence_push as first_week
import utils.other.retention_push_config as push_config
import utils.other.retention_push_rule as push_rule
import utils.other.skip_day_silence_push as skip_day
import utils.other.wear_morning as morning
from config.plan_catalog import PAID_PLAN_IDS
from database.account_deletion_marker import account_deletion_blocks_user_work
from utils.executors import db_executor, run_blocking
from utils.notification_dispatch import NotificationIntent, NotificationKind, dispatch_notification

logger = logging.getLogger(__name__)

MODE_ENV = 'SILENT_DEVICE_PUSH_MODE'
MODE_OFF, MODE_DRY_RUN, MODE_ON = 'off', 'dry_run', 'on'
RULE_KEY = 'silent-device-push'
assert RULE_KEY == push_config.SILENT_DEVICE_KEY
# The built-in values: what the push says and when unless the rule's payload says otherwise.
BUILT_IN = push_config.BUILT_IN_SILENT_DEVICE

SILENT_AFTER = timedelta(hours=BUILT_IN.silent_after_hours)
# A spell older than this is left alone: the push is for an Omi that just went quiet, not a
# reminder to a payer who stopped months ago. Two days wide, so an account missed at one 10:00
# (a failed run, the daily cap) is still inside its window at the next.
SILENT_UNTIL = timedelta(hours=BUILT_IN.silent_until_hours)
MIN_GAP = timedelta(days=7)
# Once the 7-day claim expires the spell it was spent on must be out of its window, or one
# spell could earn two pushes.
assert SILENT_UNTIL <= SILENT_AFTER + MIN_GAP

# Hard ceiling on accounts pushed per UTC day. A few times the measured daily flow of newly
# silent owners (prod dry runs 2026-12-08, see the PR), so it only binds when something is
# wrong: a capture outage makes every owner look silent, and the cap holds the damage to this
# many accounts. An account it leaves out is still in its window at its next 10:00.
MAX_SENDS_PER_DAY = BUILT_IN.daily_cap
# Ceiling on the paid-plan read of one pass, about three times today's paid accounts.
MAX_PAID_ACCOUNTS_PER_PASS = 20000

SEND_LOCAL_HOUR = BUILT_IN.send_hour_local
QUIET_HOURS_START, QUIET_HOURS_END = 22, 8
assert QUIET_HOURS_END <= SEND_LOCAL_HOUR < QUIET_HOURS_START

PUSH_BODY = BUILT_IN.body
# The app opens this on the device page (home_deep_links.dart: `settings` + `device`), the page
# the Home quiet row's Check opens. No `push_type`: the app routes an unknown one nowhere.
PUSH_DATA = {'type': 'silent_device', 'navigate_to': BUILT_IN.route}

# The job's task timeout is shared with the daily recap. No batch starts after the budget, and
# the job gives up on a pass still running at the timeout (a read that hangs), so the recap that
# runs after it is never held longer than that.
PASS_BUDGET_SECONDS = 60.0
PASS_TIMEOUT_SECONDS = PASS_BUDGET_SECONDS + 30.0
# A worker still reading when the job gives up on the pass keeps running in its thread. It takes
# no push once the pass is this old, which is before the job's timeout, so nothing is claimed or
# sent by a pass the job has already left.
CLAIM_GRACE_SECONDS = 20.0
assert PASS_BUDGET_SECONDS + CLAIM_GRACE_SECONDS < PASS_TIMEOUT_SECONDS
_BATCH_SIZE = 8

SENT, WOULD_SEND, NOT_DELIVERED, DAILY_CAP = 'sent', 'would_send', 'not_delivered', 'daily_cap'
PAST_CUTOFF = 'past_cutoff'
# Outcomes that use up one of the day's pushes.
_SPENDS_A_PUSH = frozenset({SENT, WOULD_SEND, NOT_DELIVERED})


def _sent_counter() -> PrometheusCounter:
    name = 'omi_silent_device_push_sent_total'
    try:
        return PrometheusCounter(name, 'Silent-device pushes delivered to at least one of the owner\'s devices.')
    except ValueError:
        # Fresh-module test imports share the default registry (see daily_summary_metrics).
        return getattr(REGISTRY, '_names_to_collectors')[name]


SENT_TOTAL = _sent_counter()


def env_mode() -> str:
    """off unless the env names dry_run or on; anything unreadable is off."""
    value = os.getenv(MODE_ENV, MODE_OFF).strip().lower()
    return value if value in (MODE_DRY_RUN, MODE_ON) else MODE_OFF


def mode() -> str:
    """The env var is the hard switch; the Omi rule, once written, the normal one."""
    return push_rule.mode(RULE_KEY, env_mode())


def push_title(silent_for: timedelta, plan: push_config.SilentDevicePlan = BUILT_IN, language: Any = None) -> str:
    return plan.text(silent_for.days, language)[0]


def _local_hour(time_zone: Any, now: datetime) -> Optional[int]:
    if not isinstance(time_zone, str) or not time_zone:
        return None
    try:
        return now.astimezone(pytz.timezone(time_zone)).hour
    except pytz.UnknownTimeZoneError:
        return None


def account_refusal(user: Mapping[str, Any], now: datetime, send_hour: int = SEND_LOCAL_HOUR) -> Optional[str]:
    """Why this account gets no push now, from its user document alone; None when it may.
    ``send_hour``: the local hour its push goes out in (a trial member's is the lessons')."""
    subscription = user.get('subscription')
    if not isinstance(subscription, Mapping) or subscription.get('plan') not in PAID_PLAN_IDS:
        return 'free_plan'
    if subscription.get('status', 'active') != 'active':
        return 'inactive'
    period_end = subscription.get('current_period_end')
    if not isinstance(period_end, (int, float)) or period_end <= now.timestamp():
        return 'period_closed'
    if subscription.get('cancel_at_period_end'):
        return 'cancelled'
    if user.get('notifications_enabled') is False:
        return 'notifications_off'
    local_hour = _local_hour(user.get('time_zone'), now)
    if local_hour is None:
        return 'time_zone_unknown'
    if local_hour != send_hour:
        return 'not_send_hour'
    return None


def silence_refusal(
    newest: Optional[notification_db.NewestConversation], now: datetime, plan: push_config.SilentDevicePlan = BUILT_IN
) -> Optional[str]:
    """Why this account's silence earns no push; None when its last recording is an Omi's, ended 24 to 72 hours ago."""
    if newest is None:
        return 'no_conversation'
    silent_for = now - newest.last_activity_at
    if silent_for < timedelta(hours=plan.silent_after_hours):
        return 'recorded_recently'
    if silent_for >= timedelta(hours=plan.silent_until_hours):
        return 'silent_too_long'
    if newest.source not in notification_db.OMI_DEVICE_SOURCES:
        return 'last_recording_not_omi'
    return None


class _PassClock:
    """The pass's own clock: ``now`` at its start plus the time since, and its cutoff for taking a push."""

    def __init__(self, now: datetime, started: float) -> None:
        self.members: Mapping[str, Any] = {}
        # What the trial lessons send and when, as the rule read at the start of the pass.
        self.lessons = morning.config.BUILT_IN_LESSONS
        # What this push says and when, as its rule read at the start of the pass.
        self.plan = BUILT_IN
        self._now = now
        self._started = started
        self._claim_until = started + PASS_BUDGET_SECONDS + CLAIM_GRACE_SECONDS

    def admission_time(self) -> Optional[datetime]:
        """The time to judge a push by, right now; None once the pass is past its cutoff."""
        at = monotonic()
        if at >= self._claim_until:
            return None
        return self._now + timedelta(seconds=at - self._started)


def _proof_refusal(uid: str, newest: notification_db.NewestConversation) -> Optional[str]:
    """Why the newest conversation proves no paired pendant; None when the phone app vouches for it."""
    if newest.source not in notification_db.OMI_DEVICE_SOURCES:
        return 'last_recording_not_omi'
    # The phone app's own word on this capture, or on the recording the server cut it from.
    if newest.client_platform not in notification_db.PHONE_APP_PLATFORMS:
        proven = [notification_db.recording_relayed_by_phone_app(uid, rid) for rid in newest.recording_ids]
        if not proven or not all(proven):
            return 'no_pendant_proof'
    return None


def capture_refusal(
    uid: str, newest: notification_db.NewestConversation, at: datetime, plan: push_config.SilentDevicePlan
) -> Optional[str]:
    """Why the push would be untrue although no conversation is newer: audio reached the server since
    the newest one ended (``notification_db.capture_since``, which the sibling passes ask too)."""
    day_ago = at - timedelta(hours=plan.silent_after_hours)
    capture = notification_db.capture_since(uid, newest.last_activity_at, day_ago, at)
    return None if capture is None else f'connected_{capture}'


def _consider(uid: str, user: Mapping[str, Any], now: datetime, dry_run: bool, clock: _PassClock) -> str:
    """Decide and act for one account that passed ``account_refusal``. Returns the outcome."""
    newest = notification_db.get_newest_conversation(uid)
    # A trial owner on the roster. Its admission proved the pendant and a lesson does not wait
    # for silence, so the newest conversation is not asked for either here: a conversation still
    # being recorded names no platform yet, and that used to cost an owner wearing it the lesson.
    member = morning.member(clock.members, uid, user, now, clock.lessons)
    # A trial member's push, lesson or usual reminder, goes out in the lessons' hour.
    plan = clock.plan
    send_hour = member.send_hour if member is not None else plan.send_hour_local
    if member is None:
        refusal = silence_refusal(newest, now, plan)
        if newest is None or refusal:
            return refusal or 'no_conversation'
        refusal = _proof_refusal(uid, newest)
        if refusal:
            return refusal
    if account_deletion_blocks_user_work(uid):
        return 'account_deletion'
    legacy_token = user.get('fcm_token')
    tokens = notification_db.get_all_tokens(
        uid, legacy_token=str(legacy_token) if legacy_token else None, user_document_loaded=True
    )
    if not tokens:
        return 'no_push_token'
    if member is None and claims.account_claimed(uid):
        return 'already_sent'
    # Admission. The reads above can be a minute old (longer for a worker held up in one), so the
    # account is read again and everything is judged on the clock after that read: the pass must
    # still be inside its cutoff, and plan, cancellation, notification setting, local hour and
    # the silence itself must still hold.
    fresh = notification_db.get_silent_device_user(uid) or {}
    at = clock.admission_time()
    if at is None:
        return PAST_CUTOFF
    refusal = account_refusal(fresh, at, send_hour)
    if not refusal and member is not None and morning.member(clock.members, uid, fresh, at, clock.lessons) != member:
        return 'eligibility_changed'
    if not refusal and member is None:
        refusal = silence_refusal(newest, at, plan)
    if refusal is not None:
        return refusal
    # A test-arm account of the first-week experiment that rule serves today gets its daily push,
    # never this one as well (utils/other/first_week_silence_push.py).
    if first_week.handles(uid, at):
        return 'first_week_rule'
    # Likewise a test-arm account of the skip-day experiment that rule serves today.
    if skip_day.handles(uid, at):
        return 'skip_day_rule'
    if member is None and newest is not None:
        refusal = capture_refusal(uid, newest, at, plan)
        if refusal is not None:
            return refusal
    if dry_run:
        logger.info(
            'silent_device_push dry_run would_send uid=%s silent_hours=%d time_zone=%s',
            uid,
            (at - newest.last_activity_at).total_seconds() // 3600 if newest is not None else -1,
            fresh.get('time_zone'),
        )
        return WOULD_SEND
    lesson: Optional[morning.Lesson] = None
    zone = fresh['time_zone']
    if member is not None:
        # Both arms are exposed at the same moment, before the arm decides anything.
        if not member.record(uid, at, zone):
            return 'morning_not_assigned'
        if member.arm == morning.TEST:
            lesson = morning.todays_lesson(uid, member, at, zone, clock.lessons, fresh.get('language'))
            if lesson is None:
                return 'lesson_not_started'
        else:
            # Control keeps this push under its usual rules.
            refusal = silence_refusal(newest, at, plan)
            if refusal is None and newest is not None:
                refusal = _proof_refusal(uid, newest) or capture_refusal(uid, newest, at, plan)
            if refusal or claims.account_claimed(uid):
                return refusal or 'already_sent'
    if lesson is None and newest is None:
        return 'no_conversation'
    # The cap is counted against the UTC date now, not the date the pass started on: a pass that
    # runs over midnight takes from the new day's pushes. The day's push is taken before the
    # account's claim: an account the cap leaves out keeps its claim free for its next 10:00.
    day = _utc_day(at)
    if lesson is not None:
        # Lessons have their own day count, so the cap on usual reminders never starves them.
        local_day = at.astimezone(pytz.timezone(zone)).date().isoformat()
        if not claims.claim_morning(uid, local_day, day, cap=morning.MAX_LESSONS_PER_DAY):
            return 'morning_claim_declined'
        # Kept with the claim, before the send: a lesson is never sent to the same member twice.
        claims.keep_lesson(uid, lesson.slug)
    else:
        if not claims.reserve_daily_slot(day, plan.daily_cap):
            return DAILY_CAP
        if not claims.claim_account(uid, int(MIN_GAP.total_seconds())):
            return 'already_sent'
    # Redis can be slow too. If the cutoff, the UTC date or the 10:00 hour passed while the slot
    # and the claim were taken, nothing is sent; both stay spent, which costs a push, never adds one.
    at = clock.admission_time()
    if at is None or _utc_day(at) != day or _local_hour(fresh.get('time_zone'), at) != send_hour:
        return PAST_CUTOFF
    # The dispatcher reads the deletion marker and the tokens itself, and those reads can be slow
    # as well. It asks this once more after them, right before FCM, so no push leaves on another
    # UTC date, after the 10:00 hour or after the pass was given up.
    declined: list[bool] = []

    def still_admitted() -> bool:
        last = clock.admission_time()
        admitted = last is not None and _utc_day(last) == day and _local_hour(fresh.get('time_zone'), last) == send_hour
        if admitted and member is not None and last is not None:
            admitted = member.in_trial(last)
        if not admitted:
            declined.append(True)
        return admitted

    # Only a usual reminder names the silence, and it always has a newest conversation.
    silent_for = at - newest.last_activity_at if newest is not None else timedelta(0)
    if lesson is not None:
        title, body = lesson.title, lesson.body
        data = {'type': 'wear_lesson', 'navigate_to': lesson.navigate_to, '_wear_morning': '1'}
    else:
        title, body = plan.text(silent_for.days, fresh.get('language'))
        data = {'type': 'silent_device', 'navigate_to': plan.route}
    outcome = dispatch_notification(
        NotificationIntent(
            user_id=uid,
            title=title,
            body=body,
            source='wear_morning' if lesson is not None else 'silent_device_push',
            kind=NotificationKind.SILENT_DEVICE,
            data=data,
            before_send=still_admitted,
        )
    )
    result = PAST_CUTOFF if declined else SENT if outcome.delivered else NOT_DELIVERED
    if member is not None:
        reported = morning.emit_product_event(
            uid=uid,
            event=morning.RESULT,
            properties={
                f'$feature/{member.key}': member.arm,
                'experiment': member.key,
                'arm': member.arm,
                'accepted': bool(outcome.delivered),
                'outcome': result,
                'treatment': lesson is not None,
                'daily': lesson is not None,
                'lesson': lesson.number if lesson is not None else None,
                'lesson_id': lesson.slug if lesson is not None else None,
            },
        )
        logger.info(
            'wear_morning experiment=%s arm=%s lesson=%s outcome=%s reported=%s',
            member.key,
            member.arm,
            lesson.number if lesson is not None else None,
            result,
            reported,
        )
    if result != SENT:
        return result
    SENT_TOTAL.inc()
    if lesson is not None:
        return 'morning_sent'
    logger.info('silent_device_push sent uid=%s silent_hours=%d', uid, silent_for.total_seconds() // 3600)
    return SENT


def _utc_day(at: datetime) -> str:
    return at.astimezone(timezone.utc).strftime('%Y-%m-%d')


async def run_silent_device_push(now: Optional[datetime] = None) -> Optional[Counter[str]]:
    """One pass over the accounts whose local hour is the send hour. None when the switch is off."""
    # The rule is read off the event loop: the first read of a process goes to the flag store.
    current_mode = await run_blocking(db_executor, mode)
    if current_mode == MODE_OFF:
        return None
    now = now if now is not None else datetime.now(timezone.utc)
    started = monotonic()
    deadline = started + PASS_BUDGET_SECONDS
    clock = _PassClock(now, started)
    outcomes: Counter[str] = Counter()
    dry_run = current_mode != MODE_ON
    day = _utc_day(now)
    plan = clock.plan = await run_blocking(db_executor, push_rule.plan, RULE_KEY, 'silent_device_push', logger)
    # What this pass says and when, and whether the rule's payload or the built-in values said so.
    logger.info(
        'silent_device_push config %s send_hour_local=%d daily_cap=%d silent_hours=%d-%d',
        push_rule.config_line(RULE_KEY, plan),
        plan.send_hour_local,
        plan.daily_cap,
        plan.silent_after_hours,
        plan.silent_until_hours,
    )
    # A Redis error here ends the pass: no confirmed room under the cap, no push.
    room = plan.daily_cap - await run_blocking(db_executor, claims.daily_count, day)
    # The trial roster is read before the cap is judged: lessons have their own day count, so a
    # day that has used up its usual reminders still owes the trial owners theirs.
    if not dry_run:
        clock.members = await run_blocking(db_executor, morning.roster, now)
    if clock.members:
        clock.lessons = await run_blocking(db_executor, morning.plan)
        # What this pass sends trial members and when, and whether the rule's payload said so.
        logger.info(
            'wear_morning config source=%s fingerprint=%s lessons=%d tips=%d send_hour_local=%d window_days=%d',
            clock.lessons.source,
            morning.config.fingerprint(morning.config.lessons_payload(clock.lessons)),
            len(clock.lessons.lessons),
            len(clock.lessons.tips),
            clock.lessons.send_hour_local,
            clock.lessons.window_days,
        )
    if room <= 0 and not clock.members:
        logger.info('silent_device_push pass mode=%s skipped reason=daily_cap day=%s', current_mode, day)
        outcomes['daily_cap_reached'] = 1
        return outcomes
    users = await run_blocking(db_executor, notification_db.get_paid_plan_users, MAX_PAID_ACCOUNTS_PER_PASS)
    if len(users) >= MAX_PAID_ACCOUNTS_PER_PASS:
        # The read is cut off, so some paid accounts are not considered: raise the ceiling.
        logger.error('silent_device_push paid_accounts_truncated limit=%d', MAX_PAID_ACCOUNTS_PER_PASS)
    trial: List[Tuple[str, Mapping[str, Any]]] = []
    due: List[Tuple[str, Mapping[str, Any]]] = []
    for uid, user in users:
        member = morning.member(clock.members, uid, user, now, clock.lessons)
        refusal = account_refusal(user, now, member.send_hour if member is not None else plan.send_hour_local)
        if refusal is not None:
            outcomes[refusal] += 1
        elif member is not None:
            trial.append((uid, user))
        else:
            due.append((uid, user))

    async def consider(batch: List[Tuple[str, Mapping[str, Any]]]) -> int:
        """Run one batch; returns how many of the day's usual reminders it spent (the cap's worth when it hit the cap)."""
        results = await asyncio.gather(
            *[run_blocking(db_executor, _consider, uid, user, now, dry_run, clock) for uid, user in batch],
            return_exceptions=True,
        )
        spent = 0
        for (uid, _user), result in zip(batch, results):
            if isinstance(result, BaseException):
                logger.error('silent_device_push failed uid=%s error_type=%s', uid, type(result).__name__)
                outcomes['error'] += 1
                continue
            outcomes[result] += 1
            if result == DAILY_CAP:
                spent = plan.daily_cap
            elif result in _SPENDS_A_PUSH:
                spent += 1
        return spent

    # Each 15-minute tick of the send hour starts a quarter further in, so a tick that runs out
    # of budget does not leave the same accounts unreached every time.
    def rotated(accounts: List[Tuple[str, Mapping[str, Any]]]) -> List[Tuple[str, Mapping[str, Any]]]:
        start_at = (now.minute // 15) * len(accounts) // 4
        return accounts[start_at:] + accounts[:start_at]

    # Trial owners first and outside the cap: a lesson takes no usual reminder's slot, and a
    # control owner's reminder still takes its slot atomically in ``_consider``.
    trial = rotated(trial)
    start = 0
    while start < len(trial):
        if monotonic() >= deadline:
            outcomes['trial_deferred_budget'] += len(trial) - start
            break
        batch = trial[start : start + _BATCH_SIZE]
        start += len(batch)
        room -= await consider(batch)
    due = rotated(due)
    start = 0
    while start < len(due):
        at = monotonic()
        today = _utc_day(now + timedelta(seconds=at - started))
        if today != day:
            # The pass crossed UTC midnight: the room left is the new day's.
            day = today
            room = plan.daily_cap - await run_blocking(db_executor, claims.daily_count, day)
        if room <= 0:
            # Still in their window at their next 10:00, when the cap has room again.
            outcomes[DAILY_CAP] += len(due) - start
            break
        if at >= deadline:
            # The accounts left are picked up by the next tick of the same local hour.
            outcomes['deferred_budget'] += len(due) - start
            break
        # Never more accounts in flight than pushes left today, so a dry run stops at the cap
        # exactly as a live pass does.
        batch = due[start : start + min(_BATCH_SIZE, room)]
        start += len(batch)
        room -= await consider(batch)
    logger.info(
        'silent_device_push pass mode=%s paid_accounts=%d due=%d trial_roster=%d trial_due=%d outcomes=%s',
        current_mode,
        len(users),
        len(due),
        len(clock.members),
        len(trial),
        dict(sorted(outcomes.items())),
    )
    return outcomes
