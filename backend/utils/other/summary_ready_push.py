"""The "Your summary is ready" push: one for each of a new owner's first three summarized conversations.

Runs inside the notifications job (every 15 minutes). ``SUMMARY_READY_PUSH_MODE`` is ``off``
unless set: ``dry_run`` logs who would get the push and writes nothing, ``on`` sends it. That env
var is the hard switch. The Omi rule ``summary-ready-push`` is the normal one (inactive is off,
variant ``dry_run`` a dry run) and its payload carries what the push says and when: title, plain
body, whether the body is built from the summary, the tap target, the local hours it may go in,
the daily cap and text in other languages (utils/other/retention_push_config.py). What is said
below is the built-in values, used for any field the payload leaves out, for a payload that does
not read (said at error level and counted as a ``feature_flags`` fallback) and when no rule was
written.

Who gets it:

- an account whose first app sign-in (``signup_platform_at``) is within the last 28 days, the
  index-served way to find new owners. One whose first conversation came more than 14 days
  after that sign-in leaves the read before its own 14 days are over;
- the account's oldest conversation is at most 14 days old;
- the conversation is one of the account's first three conversations, oldest first, that are
  shown in the app's list (``is_visible_conversation``: not discarded, deleted, failed, a v3
  recording row or hidden from Home) and not the recording the owner made during onboarding
  (``source == 'onboarding'``). A locked one takes its place in the three but is never pushed;
- its first usable summary was committed (``summary_completed_at``) within the last hour, so a
  summary from before the switch went on, or one the night hid, is never announced late;
- it was recorded within the last 24 hours, so audio released from a hold is never announced as new;
- notifications are on, the account has a usable time zone and it is 08:00 to 22:00 there.

An account is first asked one cheap question (any summary committed in the last hour, one
billed read), and its oldest rows are read only when the answer is yes. Just before the push is
taken the account's notification setting, time zone and the conversation itself are read again
and judged on the clock after those reads; the clock is read again after the Redis claims, and
once more by the transport right before FCM (``before_send``), so nothing leaves after the
pass's cutoff, after 22:00 local or on another UTC day than the slot it took.

At most one push per conversation and per slot (first, second, third: a card that v3 or a merge
re-creates under a new id keeps its slot) (Redis claims, 30 days), three per account ever (Redis
counter, 30 days) and ``MAX_SENDS_PER_DAY`` per UTC day across all accounts, counted against the UTC date
at the moment the push is taken; at most one per account per pass. Claims are taken before the
send and never refunded. The body is built from the stored summary alone: no extra LLM call.
Tapping it opens the conversation (``/conversation/{id}``, routed by every released app since
September 2026, the same link the long-conversation push used).

Measuring it: every send adds one to ``omi_summary_ready_push_sent_total`` and logs
``summary_ready_push sent uid=... conversation_id=...``; a dry run logs the same accounts as
``would_send`` and sends nothing; it logs each (account, conversation) once, on the tick that
owns the quarter hour its summary was committed in, and ends with ``distinct_pairs=N``.
"""

import asyncio
import hashlib
import logging
import os
from collections import Counter
from datetime import datetime, timedelta, timezone
from time import monotonic
from typing import Any, List, Mapping, Optional, Tuple

import pytz
from prometheus_client import REGISTRY, Counter as PrometheusCounter

import database.notifications as notification_db
import database.summary_ready_push as summary_db
import database.summary_ready_push_claims as claims
import utils.other.retention_push_config as push_config
import utils.other.retention_push_rule as push_rule
from database.account_deletion_marker import account_deletion_blocks_user_work
from utils.executors import db_executor, run_blocking
from utils.notification_dispatch import NotificationIntent, NotificationKind, dispatch_notification
from utils.sync.custody_keep_metrics import record_custody_cohort_signal

logger = logging.getLogger(__name__)

MODE_ENV = 'SUMMARY_READY_PUSH_MODE'
MODE_OFF, MODE_DRY_RUN, MODE_ON = 'off', 'dry_run', 'on'
RULE_KEY = 'summary-ready-push'
assert RULE_KEY == push_config.SUMMARY_READY_KEY
# The built-in values: what the push says and when unless the rule's payload says otherwise.
BUILT_IN = push_config.BUILT_IN_SUMMARY_READY

SIGNUP_LOOKBACK = timedelta(days=28)
WINDOW = timedelta(days=14)
FIRST_CONVERSATIONS = 3
# Oldest rows read per account, only once the cheap check found a fresh summary. Hidden v3
# recording rows share the collection (the longest hidden run is p99 93 rows, see
# database/conversations.py), and too few rows only misses a push, never sends a wrong one.
_FIRST_ROWS = 100
# Wider than one 15-minute tick, so a failed or skipped tick does not lose a push.
FRESH_FOR = timedelta(hours=1)
# A summary finished this long after its recording is not announced: audio released from a hold can be days old.
RECORDING_FOR = timedelta(hours=24)

# Hard ceiling on pushes per UTC day. The prod dry run on 2026-12-08 logged 3 distinct pairs in
# 45 minutes of the US night (about 100 a day at that rate); this leaves room for daytime and growth.
MAX_SENDS_PER_DAY = BUILT_IN.daily_cap
MAX_SIGNUPS_PER_PASS = 20000

QUIET_HOURS_START, QUIET_HOURS_END = BUILT_IN.send_until_hour, BUILT_IN.send_from_hour
ONBOARDING_SOURCE = 'onboarding'

PUSH_TITLE = BUILT_IN.title
FALLBACK_BODY = BUILT_IN.body
_MAX_TITLE_CHARS = 60

# Same budget discipline as the silent-device pass: the job's task timeout is shared with the
# daily recap.
PASS_BUDGET_SECONDS = 60.0
PASS_TIMEOUT_SECONDS = PASS_BUDGET_SECONDS + 30.0
_CLAIM_GRACE_SECONDS = 20.0
assert PASS_BUDGET_SECONDS + _CLAIM_GRACE_SECONDS < PASS_TIMEOUT_SECONDS
_BATCH_SIZE = 8

SENT, WOULD_SEND, NOT_DELIVERED, DAILY_CAP = 'sent', 'would_send', 'not_delivered', 'daily_cap'
# A dry run announces a summary only on the tick that owns its quarter hour (see _dry_run_owns).
WOULD_SEND_REPEAT = 'would_send_repeat'
TICK = timedelta(minutes=15)
PAST_CUTOFF = 'past_cutoff'
_SPENDS_A_PUSH = frozenset({SENT, WOULD_SEND, NOT_DELIVERED})


def _sent_counter() -> PrometheusCounter:
    name = 'omi_summary_ready_push_sent_total'
    try:
        return PrometheusCounter(name, 'Summary-ready pushes delivered to at least one of the owner\'s devices.')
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


def _plural(count: int, word: str) -> str:
    return f'{count} {word}' if count == 1 else f'{count} {word}s'


def push_text(
    conversation: summary_db.EarlyConversation, plan: push_config.SummaryReadyPlan = BUILT_IN, language: Any = None
) -> Tuple[str, str, bool]:
    """(title, body, whether the body is the plain one) for this account's push."""
    title, plain, from_summary = plan.text(language)
    body = push_body(conversation, plain) if from_summary else plain
    return title, body, body == plain


def push_body(conversation: summary_db.EarlyConversation, plain: str = FALLBACK_BODY) -> str:
    """For example "3 topics and 2 tasks from Planning with Anna"; plain when the summary says too little."""
    counts = []
    if conversation.topics > 0:
        counts.append(_plural(conversation.topics, 'topic'))
    if conversation.tasks > 0:
        counts.append(_plural(conversation.tasks, 'task'))
    title = conversation.title
    if not counts or not title:
        return plain
    if len(title) > _MAX_TITLE_CHARS:
        title = title[: _MAX_TITLE_CHARS - 3].rstrip() + '...'
    return f"{' and '.join(counts)} from {title}"


def push_data(conversation_id: str, plan: push_config.SummaryReadyPlan = BUILT_IN) -> dict:
    return {
        'type': 'summary_ready',
        'conversation_id': conversation_id,
        'navigate_to': plan.navigate_to(conversation_id),
    }


def _local_hour(time_zone: Any, now: datetime) -> Optional[int]:
    if not isinstance(time_zone, str) or not time_zone:
        return None
    try:
        return now.astimezone(pytz.timezone(time_zone)).hour
    except pytz.UnknownTimeZoneError:
        return None


def _quiet(local_hour: int, plan: push_config.SummaryReadyPlan) -> bool:
    return local_hour >= plan.send_until_hour or local_hour < plan.send_from_hour


def account_refusal(
    user: Mapping[str, Any], now: datetime, plan: push_config.SummaryReadyPlan = BUILT_IN
) -> Optional[str]:
    """Why this account gets no push now, from its user document alone; None when it may."""
    if user.get('notifications_enabled') is False:
        return 'notifications_off'
    local_hour = _local_hour(user.get('time_zone'), now)
    if local_hour is None:
        return 'time_zone_unknown'
    if _quiet(local_hour, plan):
        return 'quiet_hours'
    return None


def _excluded(row: summary_db.EarlyConversation) -> bool:
    """Rows that never count among the first three."""
    return row.discarded or row.hidden or row.source == ONBOARDING_SOURCE


def conversation_refusal(row: Optional[summary_db.EarlyConversation], now: datetime) -> Optional[str]:
    """Why this conversation's summary earns no push now; None when it may."""
    if row is None:
        return 'conversation_gone'
    if _excluded(row):
        return 'conversation_excluded'
    if row.locked:
        return 'conversation_locked'
    if row.status != 'completed':
        # Back in processing (a retry, a reprocess): the app shows the card as still writing.
        return 'not_completed'
    if not row.summary_stored or row.summary_completed_at is None:
        return 'no_summary'
    stored_at = datetime.fromtimestamp(row.summary_completed_at, tz=timezone.utc)
    if not timedelta(0) <= now - stored_at <= FRESH_FOR:
        return 'summary_not_fresh'
    if now - row.created_at > RECORDING_FOR:
        return 'recording_old'
    return None


def first_slots(rows: List[summary_db.EarlyConversation]) -> List[summary_db.EarlyConversation]:
    """The account's first three conversations that count, oldest first."""
    return [row for row in rows if not _excluded(row)][:FIRST_CONVERSATIONS]


class _PassClock:
    """The pass's own clock: ``now`` at its start plus the time since, and its cutoff for taking a push."""

    def __init__(self, now: datetime, started: float) -> None:
        # What the push says and when, as its rule read at the start of the pass.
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


def _still_admitted(
    at: Optional[datetime],
    day: str,
    time_zone: Any,
    row: summary_db.EarlyConversation,
    plan: push_config.SummaryReadyPlan = BUILT_IN,
) -> bool:
    """Clock-only checks, no I/O: inside the cutoff, same UTC day as the slot, not quiet hours, still fresh."""
    if at is None or _utc_day(at) != day:
        return False
    local_hour = _local_hour(time_zone, at)
    if local_hour is None or _quiet(local_hour, plan):
        return False
    return conversation_refusal(row, at) is None


def _tick_start(now: datetime) -> datetime:
    return now - timedelta(minutes=now.minute % 15, seconds=now.second, microseconds=now.microsecond)


def _dry_run_owns(row: summary_db.EarlyConversation, now: datetime) -> bool:
    """Whether this tick owns the summary for the dry-run count: committed in the quarter hour before it.

    A dry run claims nothing, so without this the same summary is logged on every tick of its
    fresh hour. A tick that did not run leaves its quarter hour uncounted (an undercount).
    """
    tick = _tick_start(now)
    stored_at = datetime.fromtimestamp(row.summary_completed_at or 0, tz=timezone.utc)
    return tick - TICK <= stored_at < tick


def _announced_or_stale(row: summary_db.EarlyConversation, now: datetime) -> bool:
    """The summary was committed more than the fresh window before ``now``."""
    if row.summary_completed_at is None:
        return False
    return now - datetime.fromtimestamp(row.summary_completed_at, tz=timezone.utc) > FRESH_FOR


def _consider(uid: str, user: Mapping[str, Any], now: datetime, dry_run: bool, clock: _PassClock) -> str:
    """Decide and act for one account that passed ``account_refusal``. Returns the outcome."""
    if claims.account_settled(uid):
        return 'settled'
    # One billed read and nothing transferred for the many accounts with nothing new.
    if not summary_db.has_fresh_summary(uid, (now - FRESH_FOR).timestamp()):
        return 'nothing_fresh'
    rows = summary_db.get_first_conversations(uid, _FIRST_ROWS)
    if not rows:
        return 'no_conversation'
    if now - rows[0].created_at > WINDOW:
        if not dry_run:
            claims.mark_account_settled(uid)
        return 'past_window'
    slots = first_slots(rows)
    if len(rows) >= _FIRST_ROWS and len(slots) < FIRST_CONVERSATIONS:
        # The read ran out before three kept rows: the rest are not seen. Counted so the dry run
        # shows how often; such an account can only miss a push, never get a wrong one.
        logger.info('summary_ready_push first_rows_exhausted uid=%s kept=%d', uid, len(slots))
        exhausted = True
    else:
        exhausted = False
    if len(slots) == FIRST_CONVERSATIONS and all(_announced_or_stale(row, now) for row in slots):
        # All three summaries are older than the fresh window: nothing left to announce. A stamp
        # later than ``now`` (committed while this pass reads) is "not yet", never "done".
        if not dry_run:
            claims.mark_account_settled(uid)
        return 'first_three_done'
    due = [(index, row) for index, row in enumerate(slots) if conversation_refusal(row, now) is None]
    if not due:
        return 'first_rows_exhausted' if exhausted else 'nothing_fresh'
    picked = next(
        (
            (index, row)
            for index, row in due
            if not claims.conversation_claimed(uid, row.id) and not claims.slot_claimed(uid, index)
        ),
        None,
    )
    if picked is None:
        return 'already_sent'
    slot, candidate = picked
    if account_deletion_blocks_user_work(uid):
        return 'account_deletion'
    legacy_token = user.get('fcm_token')
    tokens = notification_db.get_all_tokens(
        uid, legacy_token=str(legacy_token) if legacy_token else None, user_document_loaded=True
    )
    if not tokens:
        return 'no_push_token'
    # Admission. Read the account and the conversation again, then judge both on the clock after
    # those reads: the pass must still be inside its cutoff.
    fresh_user = summary_db.get_summary_ready_user(uid) or {}
    fresh = summary_db.get_early_conversation(uid, candidate.id)
    at = clock.admission_time()
    if at is None:
        return PAST_CUTOFF
    plan = clock.plan
    refusal = account_refusal(fresh_user, at, plan) or conversation_refusal(fresh, at)
    if refusal is not None or fresh is None:
        return refusal or 'conversation_gone'
    title, body, plain_body = push_text(fresh, plan, fresh_user.get('language'))
    if dry_run:
        if not _dry_run_owns(fresh, now):
            return WOULD_SEND_REPEAT
        logger.info(
            'summary_ready_push dry_run would_send uid=%s conversation_id=%s slot=%d fallback_body=%s',
            uid,
            fresh.id,
            slot,
            plain_body,
        )
        return WOULD_SEND
    day = _utc_day(at)
    if not claims.reserve_daily_slot(day, plan.daily_cap):
        return DAILY_CAP
    if not claims.claim_conversation(uid, fresh.id):
        return 'already_sent'
    if not claims.claim_slot(uid, slot):
        return 'already_sent'
    if not claims.reserve_account_slot(uid, FIRST_CONVERSATIONS):
        claims.mark_account_settled(uid)
        return 'account_cap'
    # Redis can be slow too. If the cutoff, the UTC date, 22:00 local or the fresh hour passed
    # while the claims were taken, nothing is sent; the claims stay spent, which costs a push,
    # never adds one.
    time_zone = fresh_user.get('time_zone')
    fresh = summary_db.get_early_conversation(uid, candidate.id)
    if fresh is None or not _still_admitted(clock.admission_time(), day, time_zone, fresh, plan):
        return PAST_CUTOFF
    # The dispatcher reads the deletion marker and the tokens itself; it asks this once more
    # after them, right before FCM.
    declined: list[bool] = []

    checked = fresh

    def still_admitted() -> bool:
        admitted = _still_admitted(clock.admission_time(), day, time_zone, checked, plan)
        if not admitted:
            declined.append(True)
        return admitted

    outcome = dispatch_notification(
        NotificationIntent(
            user_id=uid,
            title=title,
            body=body,
            source='summary_ready_push',
            kind=NotificationKind.SUMMARY_READY,
            data=push_data(fresh.id, plan),
            before_send=still_admitted,
        )
    )
    if declined:
        return PAST_CUTOFF
    if not outcome.delivered:
        return NOT_DELIVERED
    SENT_TOTAL.inc()
    record_custody_cohort_signal(uid, 'summary_ready_push_sent')
    logger.info('summary_ready_push sent uid=%s conversation_id=%s slot=%d', uid, fresh.id, slot)
    return SENT


def _utc_day(at: datetime) -> str:
    return at.astimezone(timezone.utc).strftime('%Y-%m-%d')


def _tick_order(uid: str, now: datetime) -> str:
    """A fresh order every tick, so a pass that runs out of budget does not leave the same accounts out."""
    return hashlib.sha256(f'{uid}:{_tick_start(now).isoformat()}'.encode()).hexdigest()


async def run_summary_ready_push(now: Optional[datetime] = None) -> Optional[Counter[str]]:
    """One pass over recently signed-up accounts. None when the switch is off."""
    # The rule is read off the event loop: the first read of a process goes to the flag store.
    current_mode = await run_blocking(db_executor, mode)
    if current_mode == MODE_OFF:
        return None
    now = now if now is not None else datetime.now(timezone.utc)
    started = monotonic()
    deadline = started + PASS_BUDGET_SECONDS
    clock = _PassClock(now, started)
    outcomes: Counter[str] = Counter()
    day = _utc_day(now)
    plan = clock.plan = await run_blocking(db_executor, push_rule.plan, RULE_KEY, 'summary_ready_push', logger)
    # What this pass says and when, and whether the rule's payload or the built-in values said so.
    logger.info(
        'summary_ready_push config %s send_hours_local=%d-%d daily_cap=%d body_from_summary=%s languages=%d',
        push_rule.config_line(RULE_KEY, plan),
        plan.send_from_hour,
        plan.send_until_hour,
        plan.daily_cap,
        plan.body_from_summary,
        len(plan.texts),
    )
    # A Redis error here ends the pass: no confirmed room under the cap, no push.
    room = plan.daily_cap - await run_blocking(db_executor, claims.daily_count, day)
    if room <= 0:
        logger.info('summary_ready_push pass mode=%s skipped reason=daily_cap day=%s', current_mode, day)
        outcomes['daily_cap_reached'] = 1
        return outcomes
    users = await run_blocking(db_executor, summary_db.get_recent_signups, now - SIGNUP_LOOKBACK, MAX_SIGNUPS_PER_PASS)
    if len(users) >= MAX_SIGNUPS_PER_PASS:
        # Newest first, so the oldest signups are the ones left out: raise the ceiling.
        logger.error('summary_ready_push signups_truncated limit=%d', MAX_SIGNUPS_PER_PASS)
    due: List[Tuple[str, Mapping[str, Any]]] = []
    for uid, user in users:
        refusal = account_refusal(user, now, plan)
        if refusal is None:
            due.append((uid, user))
        else:
            outcomes[refusal] += 1
    due.sort(key=lambda item: _tick_order(item[0], now))
    dry_run = current_mode != MODE_ON
    start = 0
    while start < len(due):
        at = monotonic()
        today = _utc_day(now + timedelta(seconds=at - started))
        if today != day:
            # The pass crossed UTC midnight: the room left is the new day's.
            day = today
            room = plan.daily_cap - await run_blocking(db_executor, claims.daily_count, day)
        if room <= 0:
            outcomes[DAILY_CAP] += len(due) - start
            break
        if at >= deadline:
            outcomes['deferred_budget'] += len(due) - start
            break
        # Never more accounts in flight than pushes left today, so a dry run stops at the cap
        # exactly as a live pass does.
        batch = due[start : start + min(_BATCH_SIZE, room)]
        start += len(batch)
        results = await asyncio.gather(
            *[run_blocking(db_executor, _consider, uid, user, now, dry_run, clock) for uid, user in batch],
            return_exceptions=True,
        )
        for (uid, _user), result in zip(batch, results):
            if isinstance(result, BaseException):
                logger.error('summary_ready_push failed uid=%s error_type=%s', uid, type(result).__name__)
                outcomes['error'] += 1
                continue
            outcomes[result] += 1
            if result == DAILY_CAP:
                room = 0
            elif result in _SPENDS_A_PUSH:
                room -= 1
    logger.info(
        'summary_ready_push pass mode=%s signups=%d due=%d duration_s=%.1f outcomes=%s',
        current_mode,
        len(users),
        len(due),
        monotonic() - started,
        dict(sorted(outcomes.items())),
    )
    if dry_run:
        # One would_send per (account, conversation) per pass, so this is the pass's distinct pairs.
        logger.info('summary_ready_push dry_run distinct_pairs=%d', outcomes[WOULD_SEND])
    return outcomes


async def run_summary_ready_pass(run_locked: bool) -> None:
    """The job's entry: no pass without the job's run lock, off reads nothing, and neither a
    failure nor a hang escapes (the pass is given up at its timeout)."""
    if not run_locked or env_mode() == MODE_OFF:
        return
    try:
        await asyncio.wait_for(run_summary_ready_push(), timeout=PASS_TIMEOUT_SECONDS)
    except Exception as error:
        logger.error('summary_ready_push pass failed error_type=%s', type(error).__name__)
