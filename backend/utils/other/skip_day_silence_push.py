"""Experiment ``skip-day-silence-push``: an owner past their first week who wore the pendant this
week gets one push on each of up to 3 silent days in a row (Nik, 2026-12-13, wear goal).
Pre-registration: product/experiments/skip-day-silence-push.md.

Runs inside the notifications job (every 15 minutes), after the first-week pass; a tick whose
first-week pass timed out skips it (that pass may still hold its workers).
``SKIP_DAY_SILENCE_PUSH_MODE`` is ``off`` unless set: ``dry_run`` keeps the wearer index and logs
who would be due, writing nothing else but its own de-dup key (no claim, no PostHog event, no
push); ``on`` runs the experiment.

Who is due, the same for both arms:

- any plan, past the first-week rule's days: the first proven Omi-pendant conversation (that rule's
  own reading, ``first_week.first_pendant_conversation``, kept in Redis since it never changes)
  ended more than 14 local days before today, so the first-week rule's week and the 14 days its
  outcome counts never share a day with this rule;
- wore it this week: a pendant conversation the phone app relayed ended in the last 7 days;
- silent: no conversation of a pendant source, proven or not, ended in the previous 24 hours. A
  conversation from the phone's own microphone or another device does not end the silence. The
  server keeps no pairing or connection record (the app reports neither), so conversations are
  the only server-side sign that the pendant was worn;
- the silence's 1st, 2nd or 3rd silent day: silent day 1 is the first local day whose 10:00 hour
  comes 24 hours or more after the last pendant conversation ended. Recording again starts a new
  silence. At most 3 due moments per silence, one per local day;
- no capture reached the server without a conversation (``notification_db.capture_since``): no
  offline upload that made no conversation arrived, and no capture socket whose conversation was
  not kept had audio, in the previous 24 hours, and no upload since the last pendant conversation
  is still processing, held or partial. Such an account had its pendant connected but got no
  conversation (parked or late audio), so it is not told to put it on; it is no due moment in
  either arm and keeps today's pushes;
- the 10:00 hour of the account's stored time zone (outside the 22:00 to 08:00 quiet hours),
  notifications on, a push token, the account not being deleted.

Finding the accounts. A pass cannot read every account, so it keeps a wearer index in Redis:
every pendant conversation row the phone app relayed, read once by a collection-group scan over the
``(source, created_at)`` index, adds its account with the row's end. The scan runs ``INDEX_LAG``
(24 hours) behind the clock, so a row that lands up to a day after it started (an offline upload)
is still read; a due account's rows are all at least that old. Each account's silence is then
judged from its own newest conversations, read fresh. Until the scan has caught up (about half a
day after the switch is first set) no account is looked at.

Arms. Enrollment is the Omi flag store rule ``FLAG_KEY`` (absent, inactive or 0% enrolls nobody),
and the arm is a separate hash of the uid (``ARM_HASH_KEY``), half each, never the first-week
arm's. ``control`` gets no new push: a paying owner keeps the 24 to 72 h silent-device push as
today, everyone else gets nothing. ``test`` gets this push instead: the 24 to 72 h push is held back
on a day this pass serves the account (``handles``: only while the last pass read every account in
its 10:00 hour, under 20 minutes ago) and for 7 days after each push it sends, and no push goes on a
local day another silence push already went. A due moment of either arm takes the
same claims, is recorded in PostHog as the exposure before anything is sent, and is counted in
``omi_skip_day_silence_push_due_total{arm}`` once PostHog took it. No exposure, no push.

At most one due moment per account per local day (Redis claim, 20 hours), 3 per silence, and
``MAX_DUE_PER_DAY`` per UTC day across both arms. Claims are taken before the send and never refunded.

A refusal that holds all of the 10:00 hour (past the streak or the cap, the first-week rule's
days, no pendant conversation, connected) is kept in Redis for the local day, so the hour's later
ticks read nothing again for it.

Outcomes, reported by every live pass for every exposed account, each read a day after its window
closes so late rows (offline uploads) count in both arms: for the 24 hours after each due moment,
whether a visible pendant conversation started, whether any pendant row did (a hidden v3
recording row included) and whether the read was cut (``Skip Day Silence Day Recorded``); for the
7 days after the account's first due moment, on how many a pendant conversation started, with its
push tokens then and at that first due moment, its notification setting and whether its phone
app called the API from 24 hours after the last due moment its first silence could have had
(``Skip Day Recording Days``). Push opt-out at the OS level is not visible to the server: the app
does not report it and FCM accepts sends to a muted device.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
from collections import Counter
from datetime import datetime, timedelta, timezone
from time import monotonic
from typing import Any, Dict, List, Mapping, NamedTuple, Optional, Tuple

import pytz
from prometheus_client import REGISTRY, Counter as PrometheusCounter

import database.first_week_silence_push_claims as first_week_claims
import database.notifications as notification_db
import database.silent_device_push_claims as silent_claims
import database.skip_day_silence_push as skip_db
import database.skip_day_silence_push_claims as claims
import utils.other.first_week_silence_push as first_week
from config.plan_catalog import PAID_PLAN_IDS
from database.account_deletion_marker import account_deletion_blocks_user_work
import utils.other.retention_push_config as push_config
import utils.other.retention_push_rule as push_rule
from utils import mass_sends, omi_flags
from utils.executors import db_executor, run_blocking
from utils.notification_dispatch import NotificationIntent, NotificationKind, dispatch_notification
from utils.product_telemetry import emit_product_event, get_server_posthog_client

logger = logging.getLogger(__name__)

MODE_ENV = 'SKIP_DAY_SILENCE_PUSH_MODE'
MODE_OFF, MODE_DRY_RUN, MODE_ON = 'off', 'dry_run', 'on'

FLAG_KEY = 'skip-day-silence-push'
# Salt for the arm hash, distinct from the rollout hash (``omi_flags`` buckets on ``FLAG_KEY``) and
# from the first-week arm's, so neither a rollout change nor that experiment moves an account.
ARM_HASH_KEY = 'skip-day-silence-push-arm'
CONTROL, TEST = 'control', 'test'
ARMS = (CONTROL, TEST)

EXPOSURE_EVENT = '$feature_flag_called'
DAY_RECORDED_EVENT = 'Skip Day Silence Day Recorded'
RECORDING_DAYS_EVENT = 'Skip Day Recording Days'
FEATURE_PROPERTY = f'$feature/{FLAG_KEY}'

SILENT_AFTER = timedelta(hours=24)
MAX_SILENT_DAYS = 3
# Worn this week: a phone-relayed pendant conversation ended this recently.
WORN_WITHIN = timedelta(days=7)
OUTCOME_AFTER = timedelta(hours=24)
FOLLOW_DAYS = 7
# Each outcome is read this long after its window closes, so a row that lands late (an offline
# upload, up to a day after its audio) is counted the same in both arms.
OUTCOME_READ_DELAY = timedelta(hours=24)
MAX_OUTCOME_ACCOUNTS_PER_PASS = 200
OUTCOME_RETRY = timedelta(hours=1)

# The wearer index. The scan reads rows up to this far behind the clock; one that lands later
# than this after it started is not read (4.4% of a day's wearers had only such rows, 2026-12-09).
INDEX_LAG = timedelta(hours=24)
# Rows older than the week a due moment looks at, plus the lag, are neither read nor kept.
INDEX_LOOKBACK = WORN_WITHIN + INDEX_LAG
# The scan is caught up when it is this close to its target; before that no account is looked at.
INDEX_SLACK = timedelta(hours=1)
# One query reads at most a page (a long query is cut off by Firestore's deadline), a pass at most
# a few pages within its own share of the budget: about 213k rows a day now, so a pass of 15
# minutes reads about 2,200, and the first week (about 1.5M rows) is read in about 10 hours.
INDEX_PAGE_ROWS = 5000
INDEX_PAGES_PER_PASS = 8
INDEX_BUDGET_SECONDS = 30.0
# Ceiling on the indexed accounts one pass reads, about three times this week's wearers.
MAX_WEARERS_PER_PASS = 20000
# Rows read to find the newest pendant conversation behind a newer one from another source.
RECENT_WINDOW = timedelta(hours=30)
RECENT_ROWS = 300
# Rows read per day for the 7-day outcome, and at most this many rows read whole for a due
# moment's 24 h outcome (the read stops at the first visible pendant conversation). Over 100 left
# 3% of the replay's first due moments without an answer: accounts with hundreds of hidden rows.
OUTCOME_ROWS = 200
OUTCOME_SEEN_ROWS = 500

# The 24 to 72 h silent-device push's gap (silent_device_push.MIN_GAP; tests pin the two).
OLD_PUSH_GAP = timedelta(days=7)
# Another silence push started its gap this recently: it went today, so this one does not. Less
# than the 23 hours between two local 10:00 hours.
OTHER_PUSH_TODAY = timedelta(hours=20)

# ``handles`` defers to this rule only while a pass read every account in its 10:00 hour this
# recently: longer than the 15 minutes between two ticks, shorter than two of them.
HEARTBEAT_FRESH = timedelta(minutes=20)

# Hard ceiling on due moments per UTC day, both arms together (see the PR's replay); it only binds
# when something is wrong, such as a capture outage that makes every wearer look silent.
# The built-in values: what the push says unless the payload of ``FLAG_KEY`` says otherwise
# (title, body, tap target, this cap, text in other languages; utils/other/retention_push_config.py).
BUILT_IN = push_config.BUILT_IN_SKIP_DAY
PUSH_NAME = 'skip_day_silence_push'
MAX_DUE_PER_DAY = BUILT_IN.daily_cap

SEND_LOCAL_HOUR = first_week.SEND_LOCAL_HOUR
# The first-week push's copy and tap target, word for word.
PUSH_TITLE = BUILT_IN.title
PUSH_BODY = BUILT_IN.body
PUSH_DATA = {'type': 'silent_device', 'navigate_to': BUILT_IN.route}

# Same budget discipline as the other passes: the job's task timeout is shared with the daily recap.
PASS_BUDGET_SECONDS = 60.0
PASS_TIMEOUT_SECONDS = PASS_BUDGET_SECONDS + 30.0
_CLAIM_GRACE_SECONDS = 20.0
assert PASS_BUDGET_SECONDS + _CLAIM_GRACE_SECONDS < PASS_TIMEOUT_SECONDS
assert INDEX_BUDGET_SECONDS < PASS_BUDGET_SECONDS
_BATCH_SIZE = 8

SENT, WOULD_SEND, NOT_DELIVERED, DAILY_CAP = 'sent', 'would_send', 'not_delivered', 'daily_cap'
CONTROL_DUE = 'control_would_send'
WOULD_SEND_REPEAT = 'would_send_repeat'
PAST_CUTOFF = 'past_cutoff'
EXPOSURE_NOT_ACCEPTED = 'exposure_not_accepted'
# A test-arm due moment on a local day another silence push already went: nothing is sent.
OTHER_PUSH_SENT_TODAY = 'silence_push_today'
INDEX_CATCHING_UP = 'index_catching_up'
# The first-week rule's days, its day-14 outcome's included.
FIRST_WEEK = 'first_week'
# Refusals of an account whose audio reached the server without a pendant conversation, by record
# (``notification_db.capture_since``); the pass line sums them as connected_no_conversation.
CONNECTED_PREFIX = 'connected_'
_DUE_OUTCOMES = frozenset({SENT, WOULD_SEND, NOT_DELIVERED, CONTROL_DUE, OTHER_PUSH_SENT_TODAY})
_SPENDS_A_SLOT = _DUE_OUTCOMES | {EXPOSURE_NOT_ACCEPTED}
# Refusals that hold all of an account's 10:00 hour, so later ticks of the hour read nothing again
# (``claims.refuse_today``). Not ``recorded_recently``: 24 hours since a conversation can pass inside the hour.
_HOLDS_ALL_HOUR = frozenset({'silent_too_long', 'spell_cap', 'no_pendant_conversation', FIRST_WEEK})


def _counter(name: str, documentation: str, labels: Tuple[str, ...] = ()) -> PrometheusCounter:
    try:
        return PrometheusCounter(name, documentation, labels)
    except ValueError:
        # Fresh-module test imports share the default registry (see daily_summary_metrics).
        return getattr(REGISTRY, '_names_to_collectors')[name]


SENT_TOTAL = _counter(
    'omi_skip_day_silence_push_sent_total',
    'Skip-day silence pushes delivered to at least one of the owner\'s devices.',
)
DUE_TOTAL = _counter(
    'omi_skip_day_silence_push_due_total',
    'Due moments of the skip-day silence push experiment whose exposure PostHog took, by arm.',
    ('arm',),
)
EXPOSURE_NOT_ACCEPTED_TOTAL = _counter(
    'omi_skip_day_silence_push_exposure_not_accepted_total',
    'Due moments of the skip-day silence push experiment whose exposure PostHog did not take, so nothing was sent.',
    ('arm',),
)


class Spell(NamedTuple):
    """The silence an account is in: when the last pendant conversation ended, and which silent day today is."""

    start: datetime
    silent_day: int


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
    """This uid's arm, or None when the experiment does not enroll it (no rule, or no flag store bound).
    A closed test's rule names the winner in ``variant``, which every enrolled account then gets."""
    rule = omi_flags.resolve(FLAG_KEY, uid)
    if rule is None or not rule.enabled:
        return None
    return rule.variant if rule.variant in ARMS else arm_for(uid)


def _zone(time_zone: Any) -> Optional[pytz.BaseTzInfo]:
    if not isinstance(time_zone, str) or not time_zone:
        return None
    try:
        return pytz.timezone(time_zone)
    except pytz.UnknownTimeZoneError:
        return None


def _utc_day(at: datetime) -> str:
    return at.astimezone(timezone.utc).strftime('%Y-%m-%d')


def _epoch_time(epoch: int) -> datetime:
    return datetime.fromtimestamp(epoch, tz=timezone.utc)


def silent_day(start: datetime, now: datetime, zone: pytz.BaseTzInfo) -> int:
    """Which silent day ``now`` falls on: 1 on the first local day whose 10:00 hour comes 24 hours or
    more after ``start``, then 2, 3, ... (0 or less before it)."""
    silent_from = (start + SILENT_AFTER).astimezone(zone)
    first = silent_from.date() if silent_from.hour <= SEND_LOCAL_HOUR else silent_from.date() + timedelta(days=1)
    return (now.astimezone(zone).date() - first).days + 1


def _paid(user: Mapping[str, Any], at: datetime) -> bool:
    """On a paid plan the 24 to 72 h silent-device push serves (its own plan check)."""
    subscription = user.get('subscription')
    if not isinstance(subscription, Mapping) or subscription.get('plan') not in PAID_PLAN_IDS:
        return False
    period_end = subscription.get('current_period_end')
    return (
        subscription.get('status', 'active') == 'active'
        and isinstance(period_end, (int, float))
        and period_end > at.timestamp()
        and not subscription.get('cancel_at_period_end')
    )


def spell_refusal(uid: str, now: datetime, zone: pytz.BaseTzInfo) -> Tuple[Optional[str], Optional[Spell]]:
    """Why the account is not on silent day 1 to 3 of a silence after a week it wore the pendant;
    None (with the silence) when it is. Reads the account's newest conversations fresh."""
    indexed = claims.wearer_end(uid)
    if indexed is None or now - _epoch_time(indexed) > WORN_WITHIN:
        return 'not_worn_this_week', None
    ends = [_epoch_time(indexed)]
    newest = notification_db.get_newest_conversation(uid)
    if newest is not None and newest.source in notification_db.OMI_DEVICE_SOURCES:
        ends.append(newest.last_activity_at)
    elif newest is not None:
        # A newer conversation from another source can hide a pendant one ended in the last day.
        rows = notification_db.get_conversations_from(uid, now - RECENT_WINDOW, RECENT_ROWS)
        if len(rows) >= RECENT_ROWS:
            return 'history_truncated', None
        ends += [row.last_activity_at for row in rows if row.source in notification_db.OMI_DEVICE_SOURCES]
    start = max(ends)
    if now - start < SILENT_AFTER:
        return 'recorded_recently', None
    day = silent_day(start, now, zone)
    if day > MAX_SILENT_DAYS:
        return 'silent_too_long', None
    return None, Spell(start, day)


def first_pendant_end(uid: str) -> Optional[datetime]:
    """When the account's first proven pendant conversation ended (``first_week.first_pendant_conversation``),
    kept in Redis: it never changes."""
    cached, end = claims.cached_first(uid)
    if not cached:
        first = first_week.first_pendant_conversation(uid)
        end = int(first.last_activity_at.timestamp()) if first is not None else None
        claims.cache_first(uid, end)
    return _epoch_time(end) if end is not None else None


def _day_refusal(uid: str, zone: pytz.BaseTzInfo, now: datetime) -> Tuple[Optional[str], Optional[Spell]]:
    refusal, spell = spell_refusal(uid, now, zone)
    if refusal is not None or spell is None:
        return refusal or 'no_spell', None
    if claims.spell_count(uid, int(spell.start.timestamp())) >= MAX_SILENT_DAYS:
        return 'spell_cap', None
    first_end = first_pendant_end(uid)
    if first_end is None:
        return 'no_pendant_conversation', None
    if first_week.day_number(first_end, now, zone) <= first_week.FOLLOW_DAYS:
        # The first-week rule's week and the 14 days its outcome counts.
        return FIRST_WEEK, None
    capture = notification_db.capture_since(uid, spell.start, now - SILENT_AFTER, now)
    if capture is not None:
        # Audio reached the server but no conversation came of it: not told to put it on.
        return CONNECTED_PREFIX + capture, None
    return None, spell


def day_refusal(uid: str, user: Mapping[str, Any], now: datetime) -> Tuple[Optional[str], Optional[Spell]]:
    """Why the pass takes no due moment for this account today, from its silence, its first weeks
    and what reached the server; None (with the silence) when it may. The pass and ``handles`` both
    ask this. A refusal that holds all of the 10:00 hour is kept for the local day."""
    zone = _zone(user.get('time_zone'))
    if zone is None:
        return 'time_zone_unknown', None
    local_date = now.astimezone(zone).date().isoformat()
    kept = claims.refused_today(uid, local_date)
    if kept is not None:
        return kept, None
    refusal, spell = _day_refusal(uid, zone, now)
    if refusal is not None and (refusal in _HOLDS_ALL_HOUR or refusal.startswith(CONNECTED_PREFIX)):
        claims.refuse_today(uid, local_date, refusal)
    return refusal, spell


def handles(uid: str, now: datetime) -> bool:
    """Whether this rule serves the account today, so the 24 to 72 h silent-device push must not go.

    True for an enrolled test-arm account that a live pass will reach today and may take a due
    moment for: the pass can run, the last one read every account in its 10:00 hour less than
    ``HEARTBEAT_FRESH`` ago (index caught up, nothing cut or left for lack of time), the account's
    cached time zone is in its 10:00 hour, the day's cap has room and ``day_refusal`` has nothing
    against it (notifications, tokens and deletion are the 24 to 72 h pass's own checks too); or
    the pass already took today's. A failed read raises: the caller sends nothing rather than risk
    both pushes.
    """
    if not runnable() or arm(uid) != TEST:
        return False
    if claims.claimed_today(uid):
        return True
    beat = claims.last_beat()
    if beat is None or now.timestamp() - beat > HEARTBEAT_FRESH.total_seconds():
        return False
    # The time zone the pass itself goes by (cached each day for every indexed account).
    if first_week.hour_refusal({'time_zone': claims.cached_time_zones([uid]).get(uid)}, now) is not None:
        return False
    if claims.daily_count(_utc_day(now)) >= push_rule.plan(FLAG_KEY, PUSH_NAME).daily_cap:
        return False
    user = notification_db.get_silent_device_user(uid)
    if user is None:
        return False
    refusal, _spell = day_refusal(uid, user, now)
    return refusal is None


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


def _emit(uid: str, event: str, arm_name: str, properties: Mapping[str, Any]) -> bool:
    return emit_product_event(uid=uid, event=event, properties={FEATURE_PROPERTY: arm_name, **properties})


def _push_tokens(uid: str, user: Mapping[str, Any]) -> List[str]:
    legacy = user.get('fcm_token')
    return notification_db.get_all_tokens(uid, legacy_token=str(legacy) if legacy else None, user_document_loaded=True)


# ------------------------------------------------------------------ the wearer index


def _read_index_page(since: datetime, until: datetime) -> Tuple[Dict[str, int], int, Optional[datetime]]:
    """One page of every pendant source from ``since``: the newest phone-relayed end per account, the
    rows read, and where the next page starts (None when nothing is left before ``until``)."""
    ends: Dict[str, int] = {}
    rows_read = 0
    resume: Optional[datetime] = None
    for source in notification_db.OMI_DEVICE_SOURCES:
        rows = skip_db.get_pendant_rows(source, since, until, INDEX_PAGE_ROWS)
        rows_read += len(rows)
        for row in rows:
            if row.phone_relayed:
                end = int(row.ended_at.timestamp())
                ends[row.uid] = max(end, ends.get(row.uid, end))
        if len(rows) >= INDEX_PAGE_ROWS:
            # This source has more: the next page starts at its last row (read again, harmlessly).
            last = rows[-1].created_at
            resume = last if resume is None else min(resume, last)
    return ends, rows_read, resume


def _refresh_index(now: datetime, deadline: float, outcomes: Counter[str]) -> bool:
    """Read the pendant rows since the cursor into the wearer index; True when it has caught up."""
    target = now - INDEX_LAG
    oldest = now - INDEX_LOOKBACK
    stored = claims.index_cursor()
    cursor = max(_epoch_time(0) if stored is None else datetime.fromtimestamp(stored, tz=timezone.utc), oldest)
    pages = 0
    while cursor < target and pages < INDEX_PAGES_PER_PASS and monotonic() < deadline:
        ends, rows_read, resume = _read_index_page(cursor, target)
        pages += 1
        outcomes['index_rows'] += rows_read
        following = target if resume is None else resume
        if following <= cursor:
            # A page of rows all created at one instant cannot move the cursor: step past it.
            following = cursor + timedelta(microseconds=1)
        claims.advance_index(ends, following.timestamp(), int(oldest.timestamp()))
        cursor = following
    return target - cursor <= INDEX_SLACK


async def _time_zones(uids: List[str]) -> Dict[str, Optional[str]]:
    """Each account's stored time zone: from Redis, read from Firestore for those not cached (a day)."""
    zones = await run_blocking(db_executor, claims.cached_time_zones, uids)
    missing = [uid for uid in uids if uid not in zones]
    if missing:
        read = await run_blocking(db_executor, skip_db.get_time_zones, missing)
        fresh = {uid: read.get(uid) for uid in missing}
        await run_blocking(db_executor, claims.cache_time_zones, fresh)
        zones.update(fresh)
    return zones


# ------------------------------------------------------------------ outcomes


def _day_outcome(uid: str, due_at: datetime) -> Dict[str, bool]:
    """A due moment's 24 h outcome: whether a visible pendant conversation, and whether any pendant
    row (a hidden v3 recording row included), started in the 24 hours from it, and whether the
    read was cut off before it found a visible one. The read stops at the first visible one."""
    recorded = visible = False
    read = 0
    for row in notification_db.iter_conversations_seen(uid, due_at, due_at + OUTCOME_AFTER, OUTCOME_SEEN_ROWS):
        read += 1
        if row.source in notification_db.OMI_DEVICE_SOURCES:
            recorded = True
            if row.visible:
                visible = True
                break
    return {
        'visible_conversation_within_24h': visible,
        'recorded_within_24h': recorded,
        'rows_truncated': not visible and read >= OUTCOME_SEEN_ROWS,
    }


def _recorded_within(uid: str, start: datetime, window: timedelta, rows: int) -> Tuple[bool, bool]:
    """Whether a pendant conversation started in ``[start, start + window)``, and whether the read was cut off."""
    found = notification_db.get_conversations_from(uid, start, rows)
    inside = [row for row in found if row.created_at - start < window]
    pendant = any(row.source in notification_db.OMI_DEVICE_SOURCES for row in inside)
    return pendant, not pendant and len(found) >= rows and len(inside) == len(found)


def _report_account_outcomes(uid: str, now: datetime) -> str:
    """Report what has come of age for one exposed account, then say when to look again. Returns the outcome."""
    follow = claims.follow(uid)
    if follow is None:
        claims.drop_outcomes(uid)
        return 'outcomes_unreadable'
    now_epoch = int(now.timestamp())
    retry = False
    for due_epoch, due in sorted(claims.pending_dues(uid).items()):
        due_at = _epoch_time(due_epoch)
        if now - due_at < OUTCOME_AFTER + OUTCOME_READ_DELAY:
            continue
        seen = _day_outcome(uid, due_at)
        if not claims.take_due(uid, due_epoch):
            continue
        properties = {
            **seen,
            'silent_day': due.silent_day,
            'due_index': due.due_index,
            'first_due': due.due_index == 1,
        }
        if not _emit(uid, DAY_RECORDED_EVENT, due.arm, properties):
            claims.record_due(uid, due_epoch, due.arm, due.due_index or 0, due.silent_day or 0)
            retry = True
    first_due = _epoch_time(follow.first_due_epoch)
    follow_end = first_due + timedelta(days=FOLLOW_DAYS)
    settled = claims.account_settled(uid)
    if not settled and now >= follow_end + OUTCOME_READ_DELAY:
        days, truncated = 0, False
        for day in range(FOLLOW_DAYS):
            recorded, cut = _recorded_within(uid, first_due + timedelta(days=day), timedelta(days=1), OUTCOME_ROWS)
            days += recorded
            truncated = truncated or cut
        user = notification_db.get_silent_device_user(uid) or {}
        tokens = len(_push_tokens(uid, user))
        app_active = skip_db.get_mobile_app_last_active(uid)
        # The uninstall guard both arms share: an uninstalled app calls nothing. Counted from 24 hours
        # after the last due moment the first silence could have had, so no push of either arm's
        # opened it (a test-arm push goes on silent days 1 to 3, a tap on it opens the app).
        guard_from = first_due + timedelta(days=MAX_SILENT_DAYS - follow.first_silent_day) + OUTCOME_AFTER
        settled = True
        if claims.settle_account(uid):
            properties = {
                'days_with_pendant_conversation': days,
                'rows_truncated': truncated,
                'push_tokens_at_first_due': follow.push_tokens,
                'push_tokens': tokens,
                'notifications_enabled': user.get('notifications_enabled') is not False,
                'mobile_app_active_after_first_silence': app_active is not None and app_active >= guard_from,
            }
            if not _emit(uid, RECORDING_DAYS_EVENT, arm(uid) or arm_for(uid), properties):
                claims.unsettle_account(uid)
                settled, retry = False, True
    pending = claims.pending_dues(uid)
    if settled and not pending:
        claims.drop_outcomes(uid)
        return 'outcomes_reported'
    next_at = min(
        [epoch + int((OUTCOME_AFTER + OUTCOME_READ_DELAY).total_seconds()) for epoch in pending]
        + ([] if settled else [int((follow_end + OUTCOME_READ_DELAY).timestamp())])
    )
    if retry or next_at <= now_epoch:
        next_at = max(next_at, now_epoch + int(OUTCOME_RETRY.total_seconds()))
    claims.schedule_outcomes(uid, next_at)
    return 'outcomes_pending'


async def _report_outcomes(now: datetime, started: float, deadline: float, outcomes: Counter[str]) -> None:
    """Every exposed account whose next outcome is due, up to the pass's budget."""
    at = now + timedelta(seconds=monotonic() - started)
    uids = await run_blocking(db_executor, claims.outcomes_due, int(at.timestamp()), MAX_OUTCOME_ACCOUNTS_PER_PASS)
    start = 0
    while start < len(uids):
        if monotonic() >= deadline:
            outcomes['outcomes_deferred'] += len(uids) - start
            break
        batch = uids[start : start + _BATCH_SIZE]
        start += len(batch)
        results = await asyncio.gather(
            *[run_blocking(db_executor, _report_account_outcomes, uid, at) for uid in batch], return_exceptions=True
        )
        for uid, result in zip(batch, results):
            if isinstance(result, BaseException):
                logger.error('skip_day_silence_push outcome_failed uid=%s error_type=%s', uid, type(result).__name__)
                outcomes['outcome_error'] += 1
            else:
                outcomes[result] += 1


# ------------------------------------------------------------------ one account


def _consider(uid: str, now: datetime, dry_run: bool, clock: _PassClock) -> str:
    """Decide and act for one indexed account whose cached time zone is in its 10:00 hour. Returns the outcome."""
    enrolled = arm(uid)
    if enrolled is None and not dry_run:
        return 'not_enrolled'
    # A dry run sizes the whole population, so it names the arm an account would be in.
    arm_name = enrolled or arm_for(uid)
    user = notification_db.get_silent_device_user(uid)
    if user is None:
        return 'no_account'
    refusal = first_week.hour_refusal(user, now)
    zone = _zone(user.get('time_zone'))
    if refusal is not None or zone is None:
        return refusal or 'time_zone_unknown'
    local_date = now.astimezone(zone).date().isoformat()
    if dry_run and claims.dry_run_counted(uid, local_date):
        return WOULD_SEND_REPEAT
    if not dry_run and claims.claimed_today(uid):
        return 'already_today'
    if user.get('notifications_enabled') is False:
        return 'notifications_off'
    refusal, spell = day_refusal(uid, user, now)
    if refusal is not None or spell is None:
        return refusal or 'no_spell'
    if account_deletion_blocks_user_work(uid):
        return 'account_deletion'
    tokens = _push_tokens(uid, user)
    if not tokens:
        return 'no_push_token'
    # Admission. The reads above can be a minute old, so the account and its newest conversation
    # are read again and everything is judged on the clock after those reads.
    fresh = notification_db.get_silent_device_user(uid) or {}
    newest = notification_db.get_newest_conversation(uid)
    at = clock.admission_time()
    if at is None:
        return PAST_CUTOFF
    refusal = first_week.hour_refusal(fresh, at)
    if refusal is None and fresh.get('notifications_enabled') is False:
        refusal = 'notifications_off'
    if (
        refusal is None
        and newest is not None
        and newest.source in notification_db.OMI_DEVICE_SOURCES
        and at - newest.last_activity_at < SILENT_AFTER
    ):
        refusal = 'recorded_recently'
    if refusal is not None:
        return refusal
    time_zone = str(fresh.get('time_zone'))
    day = silent_day(spell.start, at, _zone(time_zone) or zone)
    if not 1 <= day <= MAX_SILENT_DAYS:
        return 'silent_too_long'
    paid = _paid(fresh, at)
    if dry_run:
        if not claims.dry_run_count_once(uid, local_date):
            return WOULD_SEND_REPEAT
        logger.info(
            'skip_day_silence_push dry_run would_send uid=%s silent_day=%d arm=%s enrolled=%s paid=%s time_zone=%s',
            uid,
            day,
            arm_name,
            enrolled is not None,
            paid,
            time_zone,
        )
        return WOULD_SEND
    # Both arms take the same claims in the same order. The day's slot comes first: an account the
    # cap leaves out keeps its own claims free.
    utc_day = _utc_day(at)
    if not claims.reserve_daily_slot(utc_day, clock.plan.daily_cap):
        return DAILY_CAP
    if not claims.claim_today(uid):
        return 'already_today'
    if not claims.reserve_spell_slot(uid, int(spell.start.timestamp()), MAX_SILENT_DAYS):
        return 'spell_cap'

    def still_admitted() -> bool:
        last = clock.admission_time()
        return (
            last is not None
            and _utc_day(last) == utc_day
            and first_week.hour_refusal({'time_zone': time_zone}, last) is None
        )

    if not still_admitted():
        return PAST_CUTOFF
    # The due moment, identical for both arms; PostHog gets the exposure before anything is sent.
    due_epoch = int(at.timestamp())
    due_index = claims.exposure_count(uid) + 1
    claims.record_due(uid, due_epoch, arm_name, due_index, day)
    exposure = {
        '$feature_flag': FLAG_KEY,
        '$feature_flag_response': arm_name,
        'silent_day': day,
        'due_index': due_index,
        'first_due': due_index == 1,
        'paid_plan': paid,
        'push_tokens': len(tokens),
    }
    if not _emit(uid, EXPOSURE_EVENT, arm_name, exposure):
        claims.take_due(uid, due_epoch)
        EXPOSURE_NOT_ACCEPTED_TOTAL.labels(arm=arm_name).inc()
        logger.error('skip_day_silence_push exposure_not_accepted uid=%s silent_day=%d arm=%s', uid, day, arm_name)
        return EXPOSURE_NOT_ACCEPTED
    claims.record_exposure(
        uid,
        claims.Follow(due_epoch, len(tokens), day),
        due_epoch + int((OUTCOME_AFTER + OUTCOME_READ_DELAY).total_seconds()),
    )
    DUE_TOTAL.labels(arm=arm_name).inc()
    if arm_name != TEST:
        logger.info('skip_day_silence_push would_send uid=%s silent_day=%d arm=%s', uid, day, arm_name)
        return CONTROL_DUE
    # One silence push of any kind per local day: the first-week push or the 24 to 72 h push may
    # have gone already when this rule could not hold it back.
    if first_week_claims.claimed_today(uid) or silent_claims.claimed_within(
        uid, int(OLD_PUSH_GAP.total_seconds()), int(OTHER_PUSH_TODAY.total_seconds())
    ):
        logger.info('skip_day_silence_push not_sent uid=%s reason=silence_push_today', uid)
        return OTHER_PUSH_SENT_TODAY
    # The 24 to 72 h push counts this one: none of those for 7 days from now. Taken before the
    # send and never refunded, like the claims above.
    silent_claims.hold_account(uid, int(OLD_PUSH_GAP.total_seconds()))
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
            source='skip_day_silence_push',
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
    logger.info('skip_day_silence_push sent uid=%s silent_day=%d', uid, day)
    return SENT


def _tick_order(uid: str, now: datetime) -> str:
    """A fresh order every tick, so a pass that runs out of budget does not leave the same accounts out."""
    tick = now - timedelta(minutes=now.minute % 15, seconds=now.second, microseconds=now.microsecond)
    return hashlib.sha256(f'{uid}:{tick.isoformat()}'.encode()).hexdigest()


async def run_skip_day_silence_push(now: Optional[datetime] = None) -> Optional[Counter[str]]:
    """One pass: the wearer index, then the indexed accounts in their 10:00 hour, then the outcomes
    that are due. None when the switch is off."""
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
        logger.error('skip_day_silence_push pass mode=%s skipped reason=posthog_unconfigured', current_mode)
        outcomes['posthog_unconfigured'] = 1
        return outcomes
    caught_up = await run_blocking(
        db_executor, _refresh_index, now, min(deadline, started + INDEX_BUDGET_SECONDS), outcomes
    )
    members: Dict[str, int] = {}
    in_hour: List[str] = []
    day = _utc_day(now)
    plan = clock.plan = await run_blocking(db_executor, push_rule.plan, FLAG_KEY, PUSH_NAME, logger)
    # What this pass says, and whether the rule's payload or the built-in values said so.
    logger.info(
        'skip_day_silence_push config %s daily_cap=%d languages=%d',
        push_rule.config_line(FLAG_KEY, plan),
        plan.daily_cap,
        len(plan.texts),
    )
    room = plan.daily_cap - await run_blocking(db_executor, claims.daily_count, day)
    # Whether this pass reads every indexed account in its 10:00 hour; only then may the next
    # tick's 24 to 72 h pass defer to this rule (``handles``).
    complete = caught_up and room > 0
    if not caught_up:
        outcomes[INDEX_CATCHING_UP] = 1
    elif room <= 0:
        logger.info('skip_day_silence_push pass mode=%s skipped reason=daily_cap day=%s', current_mode, day)
        outcomes['daily_cap_reached'] = 1
    else:
        members = await run_blocking(
            db_executor, claims.wearers, int((now - WORN_WITHIN).timestamp()), MAX_WEARERS_PER_PASS
        )
        if len(members) >= MAX_WEARERS_PER_PASS:
            # Newest first, so the accounts left out wore longest ago: raise the ceiling.
            logger.error('skip_day_silence_push wearers_truncated limit=%d', MAX_WEARERS_PER_PASS)
            outcomes['wearers_truncated'] = 1
            complete = False
        zones = await _time_zones(list(members))
        for uid in members:
            refusal = first_week.hour_refusal({'time_zone': zones.get(uid)}, now)
            if refusal is None:
                in_hour.append(uid)
            else:
                outcomes[refusal] += 1
        if in_hour:
            skip = await run_blocking(db_executor, mass_sends.skips)
            complete = complete and skip is not mass_sends.everyone
            if left_out := sum(map(skip, in_hour)):
                outcomes['mass_send_skipped'] = left_out
            in_hour = [uid for uid in in_hour if not skip(uid)]
        in_hour.sort(key=lambda uid: _tick_order(uid, now))
    start = 0
    while start < len(in_hour):
        at = monotonic()
        today = _utc_day(now + timedelta(seconds=at - started))
        if today != day:
            day = today
            room = plan.daily_cap - await run_blocking(db_executor, claims.daily_count, day)
        if room <= 0:
            outcomes[DAILY_CAP] += len(in_hour) - start
            break
        if at >= deadline:
            outcomes['deferred_budget'] += len(in_hour) - start
            break
        batch = in_hour[start : start + min(_BATCH_SIZE, room)]
        start += len(batch)
        results = await asyncio.gather(
            *[run_blocking(db_executor, _consider, uid, now, dry_run, clock) for uid in batch],
            return_exceptions=True,
        )
        for uid, result in zip(batch, results):
            if isinstance(result, BaseException):
                logger.error('skip_day_silence_push failed uid=%s error_type=%s', uid, type(result).__name__)
                outcomes['error'] += 1
                continue
            outcomes[result] += 1
            if result == DAILY_CAP:
                room = 0
            elif result in _SPENDS_A_SLOT:
                room -= 1
    complete = complete and not any(outcomes[name] for name in ('deferred_budget', DAILY_CAP, PAST_CUTOFF))
    if complete:
        await run_blocking(db_executor, claims.beat, int(now.timestamp()))
    if not dry_run:
        await _report_outcomes(now, started, deadline, outcomes)
    logger.info(
        'skip_day_silence_push pass mode=%s complete=%s wearers=%d in_hour=%d due=%d connected_no_conversation=%d '
        'sent=%d duration_s=%.1f outcomes=%s',
        current_mode,
        complete,
        len(members),
        len(in_hour),
        sum(outcomes[name] for name in _DUE_OUTCOMES),
        sum(count for name, count in outcomes.items() if name.startswith(CONNECTED_PREFIX)),
        outcomes[SENT],
        monotonic() - started,
        dict(sorted(outcomes.items())),
    )
    return outcomes


async def run_skip_day_silence_pass(run_locked: bool) -> None:
    """The job's entry: no pass without the job's run lock, off reads nothing, and neither a
    failure nor a hang escapes (the pass is given up at its timeout)."""
    if not run_locked or mode() == MODE_OFF:
        return
    try:
        await asyncio.wait_for(run_skip_day_silence_push(), timeout=PASS_TIMEOUT_SECONDS)
    except Exception as error:
        logger.error('skip_day_silence_push pass failed error_type=%s', type(error).__name__)
