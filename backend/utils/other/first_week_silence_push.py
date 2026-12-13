"""Experiment ``first-week-daily-silence-push``: in a new owner's first week, one push on every
day Omi heard nothing (Nik, 2026-12-12). Pre-registration: product/experiments/first-week-daily-silence-push.md.

Runs inside the notifications job (every 15 minutes). ``FIRST_WEEK_SILENCE_PUSH_MODE`` is ``off``
unless set: ``dry_run`` logs who would be due and writes nothing (no claim, no PostHog event, no
push), ``on`` runs the experiment.

Who is due, the same for both arms:

- an account that first signed in to the app within the last 28 days (the index-served way to
  find new owners, as the summary-ready push does), on any plan;
- its first proven Omi-pendant conversation, oldest first: a pendant's source, and the phone app
  itself relayed the capture as a pendant's (the conversation carries the app's platform, or
  every recording the server cut it from does), the proof the 24 h silent-device push asks for;
- today is day 1 to 7 after the local day that conversation ended on. Day 0 (the same local
  day) and day 8 on are never due;
- no conversation of the account, of any source, ended in the previous 24 hours;
- it is the 10:00 hour of the account's stored time zone (outside the 22:00 to 08:00 quiet
  hours); an account with no usable time zone is never due;
- notifications are on, the account is not being deleted and it has a push token.

Just before the due moment is taken the account is read again and its notification setting,
local hour, day and silence are judged on the pass's clock at that moment; the clock is read
again after the Redis claims and once more by the transport right before FCM.

Arms. Enrollment is the Omi flag store rule ``FLAG_KEY`` (absent, inactive or 0% enrolls nobody),
and the arm is a separate hash of the uid, half each, the mechanism of
``utils.yearly_switch_price_test``. ``control`` gets no new push and keeps the 24 to 72 h
silent-device push as today. ``test`` gets this push and, inside its first week, never the
24 to 72 h one (``handles``). A due moment of either arm takes the same claims, is counted in
``omi_first_week_silence_push_due_total{arm}`` and is recorded in PostHog as the exposure
(``$feature_flag_called``) before anything is sent, so the arms are comparable.

At most one due moment per account per local day (Redis claim, 20 hours), ``MAX_PER_WEEK`` per
account, and ``MAX_DUE_PER_DAY`` per UTC day across both arms. Claims are taken before the send
and never refunded.

Outcomes, reported to PostHog by the same pass on a later day's 10:00 hour: 24 hours after each
due moment, whether a conversation started in those 24 hours (``First Week Silence Day Recorded``);
on day 15, the number of days 1 to 14 with a conversation (``First Week Recording Days``).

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
from datetime import datetime, timedelta, timezone, tzinfo
from time import monotonic
from typing import Any, List, Mapping, Optional, Tuple

import pytz
from prometheus_client import REGISTRY, Counter as PrometheusCounter

import database.first_week_silence_push_claims as claims
import database.notifications as notification_db
import database.summary_ready_push as summary_db
from database.account_deletion_marker import account_deletion_blocks_user_work
from utils import omi_flags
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

SIGNUP_LOOKBACK = timedelta(days=28)
MAX_SIGNUPS_PER_PASS = 20000
FIRST_DAY, LAST_DAY = 1, 7
# One fewer than the days of the week: a week of pure silence still leaves one day without a push.
MAX_PER_WEEK = 6
# The day-14 outcome counts days 1 to 14 and is reported from day 15.
FOLLOW_DAYS = 14
SILENT_AFTER = timedelta(hours=24)
OUTCOME_AFTER = timedelta(hours=24)

# Hard ceiling on due moments per UTC day, both arms together, so about half of it is pushes.
# Several times the flow the prod read on 2026-12-12 found (see the PR); it only binds when
# something is wrong, such as a capture outage that makes every new owner look silent.
MAX_DUE_PER_DAY = 2000

# The 24 h silent-device push's hour and quiet hours (tests pin the two modules together).
SEND_LOCAL_HOUR = 10
QUIET_HOURS_START, QUIET_HOURS_END = 22, 8
assert QUIET_HOURS_END <= SEND_LOCAL_HOUR < QUIET_HOURS_START

PUSH_TITLE = 'Omi heard nothing yesterday'
PUSH_BODY = "Put it on today. Tap to check it's connected."
# The 24 h silent-device push's tap target: the device page.
PUSH_DATA = {'type': 'silent_device', 'navigate_to': '/settings/device'}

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
# A dry run counts an account only on the first tick of its 10:00 hour.
WOULD_SEND_REPEAT = 'would_send_repeat'
PAST_CUTOFF = 'past_cutoff'
# Outcomes that are a due moment, and so use up one of the day's.
_DUE_OUTCOMES = frozenset({SENT, WOULD_SEND, NOT_DELIVERED, CONTROL_DUE})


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
    'Due moments of the first-week silence push experiment, by arm (control sends nothing).',
    ('arm',),
)


def mode() -> str:
    """off unless the env names dry_run or on; anything unreadable is off."""
    value = os.getenv(MODE_ENV, MODE_OFF).strip().lower()
    return value if value in (MODE_DRY_RUN, MODE_ON) else MODE_OFF


def arm_for(uid: str) -> str:
    """One of ``ARMS``, half each, from a hash of the uid alone."""
    index = int(omi_flags.rollout_hash(ARM_HASH_KEY, uid) * len(ARMS))
    return ARMS[min(index, len(ARMS) - 1)]


def arm(uid: str) -> Optional[str]:
    """This uid's arm, or None when the experiment does not enroll it."""
    rule = omi_flags.resolve(FLAG_KEY, uid)
    if rule is None or not rule.enabled:
        return None
    return arm_for(uid)


def _zone(time_zone: Any) -> Optional[tzinfo]:
    if not isinstance(time_zone, str) or not time_zone:
        return None
    try:
        return pytz.timezone(time_zone)
    except pytz.UnknownTimeZoneError:
        return None


def day_number(first_ended_at: datetime, now: datetime, zone: tzinfo) -> int:
    """Local days since the day the first pendant conversation ended on: 0 that day, 1 the next."""
    return (now.astimezone(zone).date() - first_ended_at.astimezone(zone).date()).days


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


def handles(uid: str, time_zone: Any, now: datetime) -> bool:
    """Whether this rule owns the account today, so the 24 to 72 h silent-device push must not go.

    True for an enrolled test-arm account inside its first week while the experiment is on. A
    failed read raises: the caller sends nothing rather than risk both pushes.
    """
    if mode() != MODE_ON or arm(uid) != TEST:
        return False
    if claims.claimed_today(uid):
        return True
    zone = _zone(time_zone)
    if zone is None:
        return False
    first = first_pendant_conversation(uid)
    return first is not None and day_number(first.last_activity_at, now, zone) <= LAST_DAY


class _PassClock:
    """The pass's own clock: ``now`` at its start plus the time since, and its cutoff for taking a push."""

    def __init__(self, now: datetime, started: float) -> None:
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


def _report_outcomes(uid: str, first: notification_db.DatedConversation, day: int, now: datetime, zone: tzinfo) -> None:
    """Report the outcomes that have come of age: each due moment's next 24 hours, then day 14."""
    for due_epoch, due_arm in sorted(claims.pending_dues(uid).items()):
        due_at = datetime.fromtimestamp(due_epoch, tz=timezone.utc)
        if now - due_at < OUTCOME_AFTER:
            continue
        # The first conversation started at or after the due moment decides it.
        after = notification_db.get_conversations_from(uid, due_at, 1)
        recorded = bool(after) and after[0].created_at - due_at <= OUTCOME_AFTER
        if not claims.take_due(uid, due_epoch):
            continue
        properties = {'recorded_within_24h': recorded, 'day': day_number(first.last_activity_at, due_at, zone)}
        if not _emit(uid, DAY_RECORDED_EVENT, due_arm, properties):
            # Not accepted: put it back for the next day's pass.
            claims.record_due(uid, due_epoch, due_arm)
    if day <= FOLLOW_DAYS:
        return
    exposed = claims.account_count(uid) > 0
    rows = notification_db.get_conversations_from(uid, first.created_at, _FOLLOW_ROWS) if exposed else []
    if not claims.settle_account(uid) or not exposed:
        return
    days = {day_number(first.last_activity_at, row.created_at, zone) for row in rows}
    _emit(
        uid,
        RECORDING_DAYS_EVENT,
        arm_for(uid),
        {
            'days_with_conversation': len([d for d in days if FIRST_DAY <= d <= FOLLOW_DAYS]),
            'rows_truncated': len(rows) >= _FOLLOW_ROWS,
        },
    )


def _consider(uid: str, user: Mapping[str, Any], now: datetime, dry_run: bool, clock: _PassClock) -> str:
    """Decide and act for one account in its 10:00 hour. Returns the outcome."""
    enrolled = arm(uid)
    if enrolled is None and not dry_run:
        return 'not_enrolled'
    # A dry run sizes the whole population, so it names the arm an account would be in.
    arm_name = enrolled or arm_for(uid)
    if not dry_run and claims.account_settled(uid):
        return 'settled'
    zone = _zone(user.get('time_zone'))
    if zone is None:
        return 'time_zone_unknown'
    first = first_pendant_conversation(uid)
    if first is None:
        return 'no_pendant_conversation'
    day = day_number(first.last_activity_at, now, zone)
    if not dry_run:
        _report_outcomes(uid, first, day, now, zone)
    if day > FOLLOW_DAYS:
        return 'past_window'
    if day > LAST_DAY:
        return 'after_first_week'
    newest = notification_db.get_newest_conversation(uid)
    refusal = due_refusal(user, first.last_activity_at, newest, now)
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
    if claims.account_count(uid) >= MAX_PER_WEEK:
        return 'week_cap'
    # Admission. The reads above can be a minute old, so the account is read again and
    # everything is judged on the clock after that read: the pass must still be inside its cutoff.
    fresh = summary_db.get_summary_ready_user(uid) or {}
    at = clock.admission_time()
    if at is None:
        return PAST_CUTOFF
    refusal = due_refusal(fresh, first.last_activity_at, newest, at)
    fresh_zone = _zone(fresh.get('time_zone'))
    if refusal is not None or fresh_zone is None:
        return refusal or 'time_zone_unknown'
    day = day_number(first.last_activity_at, at, fresh_zone)
    if dry_run:
        if now.minute >= 15:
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
    if not claims.reserve_daily_slot(utc_day, MAX_DUE_PER_DAY):
        return DAILY_CAP
    if not claims.claim_today(uid):
        return 'already_today'
    if not claims.reserve_account_slot(uid, MAX_PER_WEEK):
        return 'week_cap'
    # Redis can be slow too. If the cutoff, the UTC date or the 10:00 hour passed while the
    # claims were taken, this is no due moment; the claims stay spent.
    time_zone = fresh.get('time_zone')

    def still_admitted() -> bool:
        last = clock.admission_time()
        return last is not None and _utc_day(last) == utc_day and hour_refusal({'time_zone': time_zone}, last) is None

    if not still_admitted():
        return PAST_CUTOFF
    # The due moment, identical for both arms and recorded before anything is sent: the 24 h
    # outcome is owed from here, and PostHog gets the exposure.
    claims.record_due(uid, int(at.timestamp()), arm_name)
    DUE_TOTAL.labels(arm=arm_name).inc()
    _emit(uid, EXPOSURE_EVENT, arm_name, {'$feature_flag': FLAG_KEY, '$feature_flag_response': arm_name, 'day': day})
    if arm_name != TEST:
        logger.info('first_week_silence_push would_send uid=%s day=%d arm=%s', uid, day, arm_name)
        return CONTROL_DUE
    # The dispatcher reads the deletion marker and the tokens itself; it asks once more after
    # them, right before FCM.
    declined: list[bool] = []

    def before_send() -> bool:
        admitted = still_admitted()
        if not admitted:
            declined.append(True)
        return admitted

    outcome = dispatch_notification(
        NotificationIntent(
            user_id=uid,
            title=PUSH_TITLE,
            body=PUSH_BODY,
            source='first_week_silence_push',
            kind=NotificationKind.SILENT_DEVICE,
            data=PUSH_DATA,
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


def _flush_telemetry() -> None:
    """The job's process ends soon after the pass: hand the queued PostHog rows over now."""
    client = get_server_posthog_client(EXPOSURE_EVENT)
    if client is not None:
        client.flush()


async def run_first_week_silence_push(now: Optional[datetime] = None) -> Optional[Counter[str]]:
    """One pass over recently signed-up accounts in their 10:00 hour. None when the switch is off."""
    current_mode = mode()
    if current_mode == MODE_OFF:
        return None
    dry_run = current_mode != MODE_ON
    now = now if now is not None else datetime.now(timezone.utc)
    started = monotonic()
    deadline = started + PASS_BUDGET_SECONDS
    clock = _PassClock(now, started)
    outcomes: Counter[str] = Counter()
    if not dry_run and get_server_posthog_client(EXPOSURE_EVENT) is None:
        # An experiment whose exposures cannot be recorded is not run at all.
        logger.error('first_week_silence_push pass mode=%s skipped reason=posthog_unconfigured', current_mode)
        outcomes['posthog_unconfigured'] = 1
        return outcomes
    day = _utc_day(now)
    # A Redis error here ends the pass: no confirmed room under the cap, no push.
    room = MAX_DUE_PER_DAY - await run_blocking(db_executor, claims.daily_count, day)
    if room <= 0:
        logger.info('first_week_silence_push pass mode=%s skipped reason=daily_cap day=%s', current_mode, day)
        outcomes['daily_cap_reached'] = 1
        return outcomes
    users = await run_blocking(db_executor, summary_db.get_recent_signups, now - SIGNUP_LOOKBACK, MAX_SIGNUPS_PER_PASS)
    if len(users) >= MAX_SIGNUPS_PER_PASS:
        # Newest first, so the oldest signups are the ones left out: raise the ceiling.
        logger.error('first_week_silence_push signups_truncated limit=%d', MAX_SIGNUPS_PER_PASS)
    in_hour: List[Tuple[str, Mapping[str, Any]]] = []
    for uid, user in users:
        refusal = hour_refusal(user, now)
        if refusal is None:
            in_hour.append((uid, user))
        else:
            outcomes[refusal] += 1
    in_hour.sort(key=lambda item: _tick_order(item[0], now))
    start = 0
    while start < len(in_hour):
        at = monotonic()
        today = _utc_day(now + timedelta(seconds=at - started))
        if today != day:
            # The pass crossed UTC midnight: the room left is the new day's.
            day = today
            room = MAX_DUE_PER_DAY - await run_blocking(db_executor, claims.daily_count, day)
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
            elif result in _DUE_OUTCOMES:
                room -= 1
    if not dry_run:
        try:
            await run_blocking(db_executor, _flush_telemetry)
        except Exception as error:
            logger.error('first_week_silence_push telemetry_flush_failed error_type=%s', type(error).__name__)
    logger.info(
        'first_week_silence_push pass mode=%s signups=%d in_hour=%d due=%d sent=%d duration_s=%.1f outcomes=%s',
        current_mode,
        len(users),
        len(in_hour),
        sum(outcomes[name] for name in _DUE_OUTCOMES),
        outcomes[SENT],
        monotonic() - started,
        dict(sorted(outcomes.items())),
    )
    return outcomes


async def run_first_week_silence_pass(run_locked: bool) -> None:
    """The job's entry: no pass without the job's run lock, off reads nothing, and neither a
    failure nor a hang escapes (the pass is given up at its timeout)."""
    if not run_locked or mode() == MODE_OFF:
        return
    try:
        await asyncio.wait_for(run_first_week_silence_push(), timeout=PASS_TIMEOUT_SECONDS)
    except Exception as error:
        logger.error('first_week_silence_push pass failed error_type=%s', type(error).__name__)
