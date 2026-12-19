"""Reactivation sequence ``wear-reactivation-v1``: every owner who stops wearing the pendant gets
a push at 72 hours of silence, another 4 days later, another 7 days after that, then one every
14 days, until a new pendant recording ends the sequence (Nik, 2026-12-17, wear goal).
Pre-registration: product/experiments/wear-reactivation-v1.md.

Runs inside the notifications job (every 15 minutes), after the skip-day pass. The Omi rule
``REACTIVATION_FLAG_KEY`` is its switch: absent or inactive reads nothing; active with variant ``on`` runs the
sequence; active with any other variant is a dry run, which keeps the owner index and counts who
would get which step, and takes no claim, records no exposure and sends nothing. The rule's
payload may carry ``{"daily_cap": N}`` (steps per UTC day, both arms, at most ``MAX_DAILY_CAP``).

Who is an owner. Accounts that have paired a pendant carry ``first_device_paired_at`` and
``paired_pendants`` on ``users/{uid}`` (written by ``database/device_pairing_state.py``). A sweep
reads only those paired-pendant accounts through Firestore's ``first_device_paired_at`` index — no
full ``users`` scan and zero ``conversations`` reads during the sweep — and indexes them in Redis
with their latest pendant activity timestamp. Right before taking a step, ``_consider`` checks the
owner's newest pendant conversations so any recent recording ends the sequence before a push goes
out.

The sequence, the same for both arms. An owner's silence starts when their newest pendant row
ended. Step 1 is due once that is 72 hours ago, step 2 four days after step 1, step 3 seven days
after step 2, and a further step every 14 days, each between 10:00 and 13:59 in the owner's stored
time zone. Before a step the owner's rows are read again: a pendant row newer than the silence ends the
sequence, records ``Wear Reactivation Recorded`` when a step had been taken, and starts over from
that row (a later silence begins at step 1). A step is not taken, and is looked at again later,
when notifications are off, there is no push token or time zone, another wear push went in the
last 20 hours (the trial lesson, the 24 to 72 h push, the first-week or skip-day push), the
first-week experiment enrolls the owner and they are in its days, audio reached the server in the
last 24 hours without a conversation, or the account is being deleted.

Arms. ``control`` is ``int(sha256("wear-reactivation-v1:" + uid), 16) % 100 < 10`` and gets no
push; ``test`` gets the push. Both take the same steps on the same days and the same claims. The
owner's first step records the exposure (``$feature_flag_called``, once per owner) before
anything is sent; no exposure, no push. Every step records ``Wear Reactivation Push Result``.

Limits. One step per owner per local day, ``daily_cap`` steps per UTC day across both arms. While
more owners wait for step 1 than the day has room for (the launch), each is let in that day by a
draw of the same odds in every time zone, and the rest wait for their next 10:00. A step holds
back the 24 to 72 h push for 7 days, as the other wear pushes do.

Only pass-level counts are logged: no account id leaves this module but in the PostHog events.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import uuid
from collections import Counter
from datetime import datetime, time, timedelta, timezone
from time import monotonic
from typing import Any, Dict, List, Mapping, NamedTuple, Optional, Tuple

import pytz
from prometheus_client import REGISTRY, Counter as PrometheusCounter

import database.first_week_silence_push_claims as first_week_claims
import database.notifications as notification_db
import database.silent_device_push_claims as silent_claims
import database.skip_day_silence_push_claims as skip_day_claims
import database.wear_reactivation as reactivation_db
import database.wear_reactivation_state as state
import utils.other.first_week_silence_push as first_week
import utils.other.skip_day_silence_push as skip_day
from database.account_deletion_marker import account_deletion_blocks_user_work
from utils import omi_flags
from utils.executors import db_executor, run_blocking
from utils.notification_dispatch import NotificationIntent, NotificationKind, dispatch_notification
from utils.observability.fallback import record_fallback
from utils.product_telemetry import emit_product_event, get_server_posthog_client

logger = logging.getLogger(__name__)

REACTIVATION_FLAG_KEY = 'wear-reactivation-v1'
MODE_OFF, MODE_DRY_RUN, MODE_ON = 'off', 'dry_run', 'on'
ON_VARIANT = 'on'
CONTROL, TEST = 'control', 'test'
CONTROL_PERCENT = 10

EXPOSURE_EVENT = '$feature_flag_called'
RESULT_EVENT = 'Wear Reactivation Push Result'
RECORDED_EVENT = 'Wear Reactivation Recorded'
# The email sequence reports under the same key with channel 'email'.
CHANNEL = 'push'
FEATURE_PROPERTY = f'$feature/{REACTIVATION_FLAG_KEY}'

# Steps per UTC day, both arms together: the launch's first day, and the most the rule's payload
# may ask for. Raise the day's cap with the rule (``--payload '{"daily_cap": 10000}'``), not here.
DEFAULT_DAILY_CAP = 3000
MAX_DAILY_CAP = 30000

SILENT_AFTER = timedelta(hours=72)
STEP_GAPS = (timedelta(days=4), timedelta(days=7))
LATER_GAP = timedelta(days=14)
# A step goes out some minutes into its 10:00 hour, so the next is looked at from a little before
# the full gap: the 10:00 hour that many days later.
GAP_SLACK = timedelta(hours=2)
# A step goes out from 10:00 to 13:59 where the owner is. Owners who took a step the same morning
# fall due together (thousands in one time zone), and one hour is four passes.
SEND_LOCAL_HOUR = 10
SEND_LOCAL_HOURS = 4

# The 24 to 72 h silent-device push's gap (silent_device_push.MIN_GAP; a test pins the two).
OLD_PUSH_GAP = timedelta(days=7)
# Another wear push started its gap this recently: it went today, so this one does not.
OTHER_PUSH_TODAY = timedelta(hours=20)
# The first-week rule's days, its day-14 outcome's included (skip_day_silence_push reads the same).
FIRST_WEEK = timedelta(days=15)
CAPTURE_WINDOW = timedelta(hours=24)
# A setting that rarely changes (notifications off, no push token) is read again this much later.
SETTING_RETRY = timedelta(days=7)
DAY = timedelta(days=1)

# The sweep. Rows read per account, accounts per page, and the most accounts a pass reads during
# the first sweep and after it. Its 40 seconds read 2,500 to 6,500 accounts: a sweep takes 8 hours
# to a day.
PENDANT_ROWS = 5
SWEEP_PAGE_ACCOUNTS = 1000
SWEEP_ACCOUNTS_FIRST_LOOP = 12000
SWEEP_ACCOUNTS_PER_PASS = 3000
SWEEP_BUDGET_SECONDS = 40.0
# With more owners than this waiting, the pass is busy: the sweep gets this much and the steps the rest.
BUSY_WAITING = 300
BUSY_SWEEP_SECONDS = 10.0
_SWEEP_BATCH = 16
# Ceiling on the waiting owners one pass reads from Redis, above every owner there is.
MAX_WAITING_PER_PASS = 100000

PASS_BUDGET_SECONDS = 100.0
PASS_TIMEOUT_SECONDS = PASS_BUDGET_SECONDS + 30.0
_CLAIM_GRACE_SECONDS = 20.0
assert PASS_BUDGET_SECONDS + _CLAIM_GRACE_SECONDS < PASS_TIMEOUT_SECONDS
assert BUSY_SWEEP_SECONDS < SWEEP_BUDGET_SECONDS < PASS_BUDGET_SECONDS
_BATCH_SIZE = 16

SENT, NOT_DELIVERED, CONTROL_HELD = 'sent', 'not_delivered', 'control_held'
WOULD_SEND, WOULD_HOLD = 'would_send', 'control_would_hold'
PAST_CUTOFF, DAILY_CAP = 'past_cutoff', 'daily_cap'
EXPOSURE_NOT_ACCEPTED = 'exposure_not_accepted'
RECORDED_AGAIN = 'recorded_again'
_STEP_OUTCOMES = frozenset({SENT, NOT_DELIVERED, CONTROL_HELD, PAST_CUTOFF})
_SPENDS_A_SLOT = _STEP_OUTCOMES | {EXPOSURE_NOT_ACCEPTED, 'already_today'}


def _counter(name: str, documentation: str, labels: Tuple[str, ...] = ()) -> PrometheusCounter:
    try:
        return PrometheusCounter(name, documentation, labels)
    except ValueError:
        # Fresh-module test imports share the default registry (see daily_summary_metrics).
        return getattr(REGISTRY, '_names_to_collectors')[name]


SENT_TOTAL = _counter(
    'omi_wear_reactivation_push_sent_total',
    'Wear reactivation pushes delivered to at least one of the owner\'s devices.',
)
STEP_TOTAL = _counter(
    'omi_wear_reactivation_step_total',
    'Steps of the wear reactivation sequence taken, by arm.',
    ('arm',),
)
EXPOSURE_NOT_ACCEPTED_TOTAL = _counter(
    'omi_wear_reactivation_exposure_not_accepted_total',
    'First steps of the wear reactivation sequence whose exposure PostHog did not take, so nothing was sent.',
)


class Step(NamedTuple):
    slug: str
    title: str
    body: str
    navigate_to: str


# No account content, no price, plan or billing word: these show on a lock screen. Every claim
# is one the shipped product keeps (the release notes of 1.0.568 and 1.0.603, Omi for Mac at
# macos.omi.me, Settings > Connect AI, the evening recap); the tap targets are routes the app
# opens (app/lib/pages/home/home_deep_links.dart; a test pins them).
_WHATS_NEW = Step(
    'whats_new',
    "What's new in Omi",
    'Omi now keeps recording through reconnects, and recordings upload on their own. Put it on today.',
    '/conversations',
)
_OMI_FOR_MAC = Step(
    'omi_for_mac',
    'Omi for Mac',
    'Omi also runs on your Mac and records your calls there. Get it at macos.omi.me with the same account.',
    '/settings',
)
_CONNECT_AI = Step(
    'connect_ai',
    'Use Omi in ChatGPT and Claude',
    'Connect them in Settings. They can then answer from your Omi conversations and memories.',
    '/settings',
)
# Steps 1 to 3, in order.
SEQUENCE = (_WHATS_NEW, _OMI_FOR_MAC, _CONNECT_AI)
# Step 4 on, one every 14 days, round and round: use cases, with the three updates in between.
ROTATION = (
    Step(
        'meeting',
        'Wear Omi to your next meeting',
        'Omi writes the summary and picks out the tasks. You can read them right after.',
        '/conversations',
    ),
    Step(
        'daily_recap',
        'A recap of your day',
        'Wear Omi today. In the evening it sends you a recap of what you talked about.',
        '/conversations',
    ),
    _WHATS_NEW,
    Step(
        'ask_about_today',
        'Ask Omi about your day',
        'Wear Omi today, then open chat tonight and ask what you talked about.',
        '/chat',
    ),
    Step(
        'tasks',
        'Let Omi keep your tasks',
        'Wear Omi today. It picks out the tasks you mention and lists them in Tasks.',
        '/action-items',
    ),
    _OMI_FOR_MAC,
    Step(
        'memories',
        'Omi remembers for you',
        'Wear Omi today. It saves the facts you mention, and you can read them in Memories.',
        '/memories',
    ),
    Step(
        'search',
        'Find anything you said',
        'Wear Omi today. Later, search a name or a topic and Omi shows the conversation.',
        '/search',
    ),
    _CONNECT_AI,
)


def step_for(number: int) -> Step:
    """The step an owner's silence takes as its ``number``-th (1 for the first)."""
    if number <= len(SEQUENCE):
        return SEQUENCE[max(number, 1) - 1]
    return ROTATION[(number - len(SEQUENCE) - 1) % len(ROTATION)]


def gap_after(number: int) -> timedelta:
    """How long after its ``number``-th step a silence takes the next."""
    return STEP_GAPS[number - 1] if number <= len(STEP_GAPS) else LATER_GAP


def step_label(number: int) -> str:
    return f'r{number}' if number <= len(SEQUENCE) else 'later'


def settings() -> Tuple[str, int]:
    """(mode, the day's cap) from the Omi rule; off when it is absent or inactive."""
    rule = omi_flags.snapshot().rules.get(REACTIVATION_FLAG_KEY)
    if rule is None or not rule.active:
        return MODE_OFF, 0
    cap = DEFAULT_DAILY_CAP
    if rule.payload:
        try:
            raw: object = json.loads(rule.payload)
            asked = raw.get('daily_cap') if isinstance(raw, dict) else None
            if isinstance(asked, bool) or not isinstance(asked, int) or asked < 0:
                raise ValueError('daily_cap')
            cap = min(asked, MAX_DAILY_CAP)
        except ValueError:
            # An unreadable payload keeps the launch cap, never a higher one.
            logger.error('wear_reactivation payload_unreadable daily_cap=%d', DEFAULT_DAILY_CAP)
            record_fallback(
                component='feature_flags',
                from_mode='wear_reactivation_payload_cap',
                to_mode='wear_reactivation_default_cap',
                reason='other',
                outcome='degraded',
                log=logger,
            )
    return (MODE_ON if rule.variant == ON_VARIANT else MODE_DRY_RUN), cap


def arm_for(uid: str) -> str:
    """control for a tenth of owners, from a hash of the uid alone (the Support email uses the same rule)."""
    bucket = int(hashlib.sha256(f'{REACTIVATION_FLAG_KEY}:{uid}'.encode()).hexdigest(), 16) % 100
    return CONTROL if bucket < CONTROL_PERCENT else TEST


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


def in_send_hour(at: datetime, zone: pytz.BaseTzInfo) -> bool:
    return SEND_LOCAL_HOUR <= at.astimezone(zone).hour < SEND_LOCAL_HOUR + SEND_LOCAL_HOURS


def next_send_hour(after: datetime, zone: pytz.BaseTzInfo) -> datetime:
    """The start of the zone's first 10:00 hour that begins after ``after``."""
    local = after.astimezone(zone)
    day = local.date() if local.hour < SEND_LOCAL_HOUR else local.date() + DAY
    return zone.localize(datetime.combine(day, time(SEND_LOCAL_HOUR))).astimezone(timezone.utc)


def _draw(uid: str, local_date: str) -> float:
    """The owner's draw for one local day, in [0, 1): the same on every tick of its 10:00 hour."""
    return (
        int(hashlib.sha256(f'{REACTIVATION_FLAG_KEY}:admit:{uid}:{local_date}'.encode()).hexdigest()[:13], 16) / 16**13
    )


class _PassClock:
    """The pass's own clock: ``now`` at its start plus the time since, and its cutoff for taking a step."""

    def __init__(self, now: datetime, started: float) -> None:
        self._now = now
        self._started = started
        self._claim_until = started + PASS_BUDGET_SECONDS + _CLAIM_GRACE_SECONDS

    def admission_time(self) -> Optional[datetime]:
        """The time to judge a step by, right now; None once the pass is past its cutoff."""
        at = monotonic()
        if at >= self._claim_until:
            return None
        return self._now + timedelta(seconds=at - self._started)


def _push_tokens(uid: str, user: Mapping[str, Any]) -> List[str]:
    legacy = user.get('fcm_token')
    return notification_db.get_all_tokens(uid, legacy_token=str(legacy) if legacy else None, user_document_loaded=True)


# ------------------------------------------------------------------ the owner index


def _report_recorded(uid: str, arm_name: str, stored: state.Owner, last_end: int) -> bool:
    """The owner recorded again after a step: the sequence's outcome, timed at the recording."""
    properties: Dict[str, Any] = {
        FEATURE_PROPERTY: arm_name,
        'channel': CHANNEL,
        'arm': arm_name,
        'steps': stored.step,
        'last_step_id': step_for(stored.step).slug,
        'silent_days': (last_end - (stored.lapse or last_end)) // 86400,
    }
    if stored.last_step_at is not None:
        properties['hours_since_last_step'] = max(0, last_end - stored.last_step_at) // 3600
    return emit_product_event(uid=uid, event=RECORDED_EVENT, properties=properties, timestamp=_epoch_time(last_end))


def _observe(uid: str, time_zone: Optional[str], stored: state.Owner, last_end: int) -> str:
    """Bring what is stored about an owner in line with the end of their newest pendant row."""
    if stored.lapse is not None and last_end <= stored.lapse:
        if time_zone != stored.time_zone:
            state.set_time_zone(uid, time_zone)
        if stored.next_at is None:
            state.look_again({uid: stored.lapse + int(SILENT_AFTER.total_seconds())})
        return 'unchanged'
    # Recorded again after a step: the outcome, counted by arm in the pass line as well (PostHog
    # keeps the event for a sample of owners only until it is on the keep list).
    arm_name = (state.assigned_arm(uid) or arm_for(uid)) if stored.lapse is not None and stored.step > 0 else None
    if arm_name is not None and not _report_recorded(uid, arm_name, stored, last_end):
        # Kept as it was, so a later read reports it.
        return 'recorded_not_reported'
    state.start_lapse(uid, last_end, last_end + int(SILENT_AFTER.total_seconds()), time_zone)
    if arm_name is not None:
        return f'{RECORDED_AGAIN}:{arm_name}'
    return 'new_owner' if stored.lapse is None else 'wearing'


def _encode_sweep_cursor(account: reactivation_db.Account) -> Optional[str]:
    if account.first_device_paired_at is None:
        return None
    dt = account.first_device_paired_at
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return f'{dt.astimezone(timezone.utc).isoformat()}|{account.uid}'


def _decode_sweep_cursor(raw: Optional[str]) -> Optional[Tuple[datetime, str]]:
    """Decode ``<iso_utc>|<uid>``; legacy bare-uid cursors return None to restart on the indexed sweep."""
    if not raw or '|' not in raw:
        return None
    ts_text, _, uid = raw.partition('|')
    if not uid:
        return None
    try:
        dt = datetime.fromisoformat(ts_text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc), uid


def _sweep_account(account: reactivation_db.Account) -> str:
    last_seen = account.last_pendant_seen_at or account.first_device_paired_at
    if last_seen is None:
        return 'no_pendant_state'
    stored = state.owner(account.uid)
    return _observe(account.uid, account.time_zone, stored, int(last_seen.timestamp()))


async def _sweep(deadline: float, outcomes: Counter[str]) -> None:
    """Read the next slice of paired-pendant accounts into the owner index (zero conversation reads)."""
    raw_cursor, loops = await run_blocking(db_executor, state.sweep_position)
    cursor = _decode_sweep_cursor(raw_cursor)
    room = SWEEP_ACCOUNTS_FIRST_LOOP if loops == 0 else SWEEP_ACCOUNTS_PER_PASS
    while room > 0 and monotonic() < deadline:
        page = await run_blocking(
            db_executor, reactivation_db.get_paired_accounts_page, cursor, min(SWEEP_PAGE_ACCOUNTS, room)
        )
        if not page:
            loops += 1
            outcomes['sweep_finished'] += 1
            await run_blocking(db_executor, state.save_sweep, None, loops)
            return
        for start in range(0, len(page), _SWEEP_BATCH):
            if monotonic() >= deadline:
                return
            batch = page[start : start + _SWEEP_BATCH]
            results = await asyncio.gather(
                *[run_blocking(db_executor, _sweep_account, account) for account in batch],
                return_exceptions=True,
            )
            failed = [result for result in results if isinstance(result, BaseException)]
            if len(failed) == len(batch):
                # Nothing could be read: the same accounts are read again by the next pass.
                logger.error('wear_reactivation sweep_failed error_type=%s', type(failed[0]).__name__)
                outcomes['sweep_stopped'] += 1
                return
            for result in results:
                outcomes['sweep_error' if isinstance(result, BaseException) else f'sweep_{result}'] += 1
            encoded = _encode_sweep_cursor(batch[-1])
            cursor = _decode_sweep_cursor(encoded)
            room -= len(batch)
            await run_blocking(db_executor, state.save_sweep, encoded, loops)


# ------------------------------------------------------------------ a step


def _result(uid: str, arm_name: str, number: int, step: Step, outcome: str, silent_days: int) -> bool:
    return emit_product_event(
        uid=uid,
        event=RESULT_EVENT,
        properties={
            FEATURE_PROPERTY: arm_name,
            'experiment': REACTIVATION_FLAG_KEY,
            'channel': CHANNEL,
            'arm': arm_name,
            'step': number,
            'step_id': step.slug,
            'outcome': outcome,
            'accepted': outcome == SENT,
            'silent_days': silent_days,
        },
    )


def _consider(uid: str, now: datetime, dry_run: bool, cap: int, clock: _PassClock) -> str:
    """Decide and act for one owner whose next step may be looked at and whose stored time zone is
    in its 10:00 hour. Returns the outcome, ``outcome:step`` for one a step was (or would be) taken for."""

    def later(at: datetime) -> None:
        state.look_again({uid: int(at.timestamp())})

    user = notification_db.get_silent_device_user(uid)
    if user is None:
        state.forget(uid)
        return 'no_account'
    time_zone = user.get('time_zone')
    zone = _zone(time_zone)
    if zone is None:
        state.set_time_zone(uid, None)
        later(now + DAY)
        return 'time_zone_unknown'
    tomorrow = next_send_hour(now, zone)
    if not in_send_hour(now, zone):
        state.set_time_zone(uid, str(time_zone))
        later(tomorrow)
        return 'not_send_hour'
    if not dry_run and state.claimed_today(uid):
        later(tomorrow)
        return 'already_today'
    history = reactivation_db.get_pendant_history(uid, PENDANT_ROWS)
    stored = state.owner(uid)
    if history is None and stored.lapse is None:
        state.forget(uid)
        return 'no_pendant_row'
    # An owner indexed with no pendant conversation (one who paired a pendant and never recorded
    # with it, or whose conversations are gone) keeps their place: their silence has not ended.
    last_end = int(history.last_end.timestamp()) if history is not None else int(stored.lapse or 0)
    if stored.lapse is None or last_end > stored.lapse:
        # Wearing again: the sequence ends here and starts over from this recording.
        return _observe(uid, str(time_zone), stored, last_end)
    silent_since = _epoch_time(stored.lapse)
    if now - silent_since < SILENT_AFTER:
        later(silent_since + SILENT_AFTER)
        return 'recorded_recently'
    if user.get('notifications_enabled') is False:
        later(now + SETTING_RETRY)
        return 'notifications_off'
    if (
        first_week_claims.claimed_today(uid)
        or skip_day_claims.claimed_today(uid)
        or silent_claims.claimed_within(uid, int(OLD_PUSH_GAP.total_seconds()), int(OTHER_PUSH_TODAY.total_seconds()))
    ):
        later(tomorrow)
        return 'wear_push_today'
    if now - silent_since < FIRST_WEEK and first_week.arm(uid) is not None:
        # Only an owner this new can still be in the first-week rule's days, and only one that
        # experiment enrolls is left to it.
        first = skip_day.first_pendant_end(uid)
        if first is not None and now - first < FIRST_WEEK:
            later(tomorrow)
            return 'first_week'
    capture = notification_db.capture_since(uid, now - CAPTURE_WINDOW, now - CAPTURE_WINDOW, now)
    if capture is not None:
        # The pendant is connected and its audio made no conversation: not told to put it on.
        later(tomorrow)
        return f'connected_{capture}'
    if account_deletion_blocks_user_work(uid):
        state.forget(uid)
        return 'account_deletion'
    tokens = _push_tokens(uid, user)
    if not tokens:
        later(now + SETTING_RETRY)
        return 'no_push_token'
    at = clock.admission_time()
    if at is None or not in_send_hour(at, zone):
        return PAST_CUTOFF
    number = stored.step + 1
    step, label, arm_name = step_for(number), step_label(number), arm_for(uid)
    silent_days = int((at - silent_since).total_seconds()) // 86400
    if dry_run:
        # Counted once a day: looked at again in tomorrow's 10:00 hour.
        later(tomorrow)
        return f'{WOULD_SEND if arm_name == TEST else WOULD_HOLD}:{label}'
    # Both arms take the same claims in the same order. The day's slot comes first: an owner the
    # cap leaves out keeps their own claim free.
    utc_day = _utc_day(at)
    if not state.reserve_daily_slot(utc_day, cap):
        return DAILY_CAP
    if not state.claim_today(uid):
        later(tomorrow)
        return 'already_today'

    def still_admitted() -> bool:
        last = clock.admission_time()
        return last is not None and _utc_day(last) == utc_day and in_send_hour(last, zone)

    if not still_admitted():
        return PAST_CUTOFF
    if state.assigned_arm(uid) is None:
        # The owner's one exposure, before anything is sent. One PostHog does not take sends nothing.
        exposure = {
            '$feature_flag': REACTIVATION_FLAG_KEY,
            '$feature_flag_response': arm_name,
            FEATURE_PROPERTY: arm_name,
            'channel': CHANNEL,
            'step': number,
            'silent_days': silent_days,
            'push_tokens': len(tokens),
            '$insert_id': str(uuid.uuid5(uuid.NAMESPACE_URL, f'{REACTIVATION_FLAG_KEY}/{uid}')),
        }
        if not emit_product_event(uid=uid, event=EXPOSURE_EVENT, properties=exposure):
            EXPOSURE_NOT_ACCEPTED_TOTAL.inc()
            later(tomorrow)
            return EXPOSURE_NOT_ACCEPTED
        state.mark_assigned(uid, arm_name)
    at_epoch = int(at.timestamp())
    state.take_step(uid, number, at_epoch, at_epoch + int((gap_after(number) - GAP_SLACK).total_seconds()))
    STEP_TOTAL.labels(arm=arm_name).inc()
    if arm_name != TEST:
        _result(uid, arm_name, number, step, CONTROL_HELD, silent_days)
        return f'{CONTROL_HELD}:{label}'
    # The 24 to 72 h push counts this one: none of those for 7 days from now. Taken before the
    # send and never refunded, like the claims above.
    silent_claims.hold_account(uid, int(OLD_PUSH_GAP.total_seconds()))
    declined: list[bool] = []

    def before_send() -> bool:
        admitted = still_admitted()
        if not admitted:
            declined.append(True)
        return admitted

    delivery = dispatch_notification(
        NotificationIntent(
            user_id=uid,
            title=step.title,
            body=step.body,
            source='wear_reactivation',
            kind=NotificationKind.SILENT_DEVICE,
            # ``_wear_morning``: one notification slot for wear pushes and an hour to live, so an
            # offline phone does not get the morning's push in the evening (utils/notifications.py).
            data={'type': 'wear_reactivation', 'navigate_to': step.navigate_to, '_wear_morning': '1'},
            before_send=before_send,
        )
    )
    outcome = PAST_CUTOFF if declined else SENT if delivery.delivered else NOT_DELIVERED
    _result(uid, arm_name, number, step, outcome, silent_days)
    if outcome == SENT:
        SENT_TOTAL.inc()
    return f'{outcome}:{label}'


def _tick_order(uid: str, now: datetime) -> str:
    """A fresh order every tick, so a pass that runs out of budget does not leave the same owners out."""
    tick = now - timedelta(minutes=now.minute % 15, seconds=now.second, microseconds=now.microsecond)
    return hashlib.sha256(f'{uid}:{tick.isoformat()}'.encode()).hexdigest()


async def _owners_in_hour(now: datetime, room: Optional[int], outcomes: Counter[str]) -> List[str]:
    """The waiting owners to look at now. Those outside their 10:00 hour move to their next one, and
    while more wait for step 1 than the day has ``room`` for (None: no cap, a dry run), so do
    those of them the day's draw leaves out."""
    now_epoch = int(now.timestamp())
    waiting = await run_blocking(db_executor, state.waiting, now_epoch, MAX_WAITING_PER_PASS)
    places = await run_blocking(db_executor, state.places, waiting)
    moved: Dict[str, int] = {}
    in_hour: List[Tuple[str, pytz.BaseTzInfo, int]] = []
    for uid in waiting:
        time_zone, steps = places.get(uid, (None, 0))
        zone = _zone(time_zone)
        if zone is None:
            # The sweep keeps the stored time zone fresh; one that appears is found within a day.
            moved[uid] = now_epoch + int(DAY.total_seconds())
            outcomes['time_zone_unknown'] += 1
        elif not in_send_hour(now, zone):
            moved[uid] = int(next_send_hour(now, zone).timestamp())
            outcomes['moved_to_send_hour'] += 1
        else:
            in_hour.append((uid, zone, steps))
    await run_blocking(db_executor, state.look_again, moved)
    share = 1.0
    if room is not None:
        # Everyone whose step may be looked at within a day, this hour's included.
        within_a_day = await run_blocking(db_executor, state.waiting_count, now_epoch + int(DAY.total_seconds()))
        share = min(1.0, max(room, 0) / max(within_a_day, 1))
    admitted: List[str] = []
    hours_left: Dict[str, int] = {}
    left_out: Dict[str, int] = {}
    for uid, zone, steps in in_hour:
        local = now.astimezone(zone)
        # Only the first step waits its turn: an owner already in the sequence keeps their days.
        if steps == 0 and _draw(uid, local.date().isoformat()) >= share:
            left_out[uid] = int(next_send_hour(now, zone).timestamp())
        else:
            admitted.append(uid)
            hours_left[uid] = SEND_LOCAL_HOUR + SEND_LOCAL_HOURS - local.hour
    if left_out:
        outcomes['not_drawn_today'] += len(left_out)
        await run_blocking(db_executor, state.look_again, left_out)
    # Owners whose send hours end soonest go first: a pass that runs out of time leaves out those
    # with hours still to go, not those who would wait a day.
    admitted.sort(key=lambda uid: (hours_left[uid], _tick_order(uid, now)))
    return admitted


async def run_wear_reactivation(now: Optional[datetime] = None) -> Optional[Counter[str]]:
    """One pass: a slice of the account sweep, then the owners whose step is due in their 10:00
    hour. None when the rule is off."""
    current_mode, cap = settings()
    if current_mode == MODE_OFF:
        return None
    dry_run = current_mode != MODE_ON
    now = now if now is not None else datetime.now(timezone.utc)
    started = monotonic()
    deadline = started + PASS_BUDGET_SECONDS
    clock = _PassClock(now, started)
    outcomes: Counter[str] = Counter()
    if not dry_run and get_server_posthog_client(EXPOSURE_EVENT) is None:
        logger.error('wear_reactivation pass mode=%s skipped reason=posthog_unconfigured', current_mode)
        outcomes['posthog_unconfigured'] = 1
        return outcomes
    due = await run_blocking(db_executor, state.waiting_count, int(now.timestamp()))
    await _sweep(started + (BUSY_SWEEP_SECONDS if due > BUSY_WAITING else SWEEP_BUDGET_SECONDS), outcomes)
    day = _utc_day(now)
    room = cap - await run_blocking(db_executor, state.daily_count, day)
    if not dry_run and room <= 0:
        # Nobody is looked at or moved: owners in their 10:00 hour keep waiting for tomorrow's.
        outcomes['daily_cap_reached'] = 1
        in_hour: List[str] = []
    else:
        in_hour = await _owners_in_hour(now, None if dry_run else room, outcomes)
    start = 0
    while start < len(in_hour):
        at = monotonic()
        today = _utc_day(now + timedelta(seconds=at - started))
        if today != day:
            day = today
            room = cap - await run_blocking(db_executor, state.daily_count, day)
        if not dry_run and room <= 0:
            outcomes[DAILY_CAP] += len(in_hour) - start
            break
        if at >= deadline:
            outcomes['deferred_budget'] += len(in_hour) - start
            break
        batch = in_hour[start : start + (_BATCH_SIZE if dry_run else min(_BATCH_SIZE, room))]
        start += len(batch)
        results = await asyncio.gather(
            *[run_blocking(db_executor, _consider, uid, now, dry_run, cap, clock) for uid in batch],
            return_exceptions=True,
        )
        for result in results:
            if isinstance(result, BaseException):
                logger.error('wear_reactivation failed error_type=%s', type(result).__name__)
                outcomes['error'] += 1
                continue
            outcomes[result] += 1
            name = result.partition(':')[0]
            if name == DAILY_CAP:
                room = 0
            elif name in _SPENDS_A_SLOT:
                room -= 1
    owners, waiting_now = await asyncio.gather(
        run_blocking(db_executor, state.owner_count),
        run_blocking(db_executor, state.waiting_count, int(now.timestamp())),
    )
    logger.info(
        'wear_reactivation pass mode=%s daily_cap=%d owners=%d waiting=%d in_hour=%d steps=%d sent=%d '
        'recorded_again=%d duration_s=%.1f outcomes=%s',
        current_mode,
        cap,
        owners,
        waiting_now,
        len(in_hour),
        sum(count for name, count in outcomes.items() if name.partition(':')[0] in _STEP_OUTCOMES),
        sum(count for name, count in outcomes.items() if name.partition(':')[0] == SENT),
        sum(count for name, count in outcomes.items() if RECORDED_AGAIN in name),
        monotonic() - started,
        dict(sorted(outcomes.items())),
    )
    return outcomes


async def run_wear_reactivation_pass(run_locked: bool) -> None:
    """The job's entry: no pass without the job's run lock, off reads nothing, and neither a
    failure nor a hang escapes (the pass is given up at its timeout)."""
    if not run_locked:
        return
    try:
        if settings()[0] != MODE_OFF:
            await asyncio.wait_for(run_wear_reactivation(), timeout=PASS_TIMEOUT_SECONDS)
    except Exception as error:
        logger.error('wear_reactivation pass failed error_type=%s', type(error).__name__)
