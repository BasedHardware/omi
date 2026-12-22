"""Release Go-held audio of owners whose cloud transcription is covered.

workerd parks a chunk at admission when the owner is not covered, and fails it six days
later. ``resolve_transcription_allowance`` is the one answer to who is covered; this signs
that answer and workerd obeys it: everything when there is no limit, otherwise the oldest
audio that fits. The Free plan's monthly minutes do not count: that audio waits for the
owner's own Process choice.

``reconcile`` runs every minute under one lease and does two things:
- asks for each release owed by a saved plan or grant (``database.go_paid_release``);
- reviews, four times a day, every owner whose held audio is due within a day or expired
  with its audio still stored, so a writer that never asked cannot lose it.
"""

from collections import Counter as Tally
from datetime import datetime, timezone
import json
import logging
import os
import time

from prometheus_client import Counter

from config.go_batch import session_log_configured
from config.policy.kill_switches import kill_switch
from database import go_paid_release as store
from database import redis_db
from database import users as users_db
from models.users import PlanType
from utils import support_credit
from utils.batch_pipeline import go_session
from utils.batch_pipeline.go_transport import GoAdmissionUnavailable
from utils.observability.fallback import record_fallback
from utils.subscription import (
    TRANSCRIPTION_ALLOWANCE_TRANSIENT_REASONS,
    resolve_transcription_allowance,
    transcription_allowance_seconds,
)

logger = logging.getLogger(__name__)

SWITCH = 'BATCH_GO_COVER_RELEASE_ENABLED'
# Comma-separated cover groups the review may release; empty is every group. For a staged first run.
GROUPS_ENV = 'BATCH_GO_COVER_RELEASE_GROUPS'
CALL_TIMEOUT_SECONDS = 5
RETRY_AFTER_SECONDS = 120
MAX_RETRY_WAIT_SECONDS = 3600
RECONCILE_INTERVAL_SECONDS = 60
# workerd's PaidReleaseRate: seconds of released audio it makes claimable per second.
RELEASE_RATE = 4
# workerd fails a parked chunk 6 days after staging; the review recovers what an intent could not.
GIVE_UP_SECONDS = 6 * 24 * 3600

REVIEW_STATE = 'go_cover_review'
REVIEW_EVERY_SECONDS = 6 * 3600
REVIEW_PAGE = 25
# Audio released per UTC day by plan saves and the review together. One workerd call releases at
# most 8 h, so a day stays under 108 h: $13 if every hour went to the dearest vendor at $0.12.
# Past it, an intent is deferred and the review only counts; the audio stays held or stored.
DAILY_SECONDS = 100 * 3600

REVIEWED = Counter(
    'omi_go_cover_review_total', 'Owners and chunks seen by the Go held-audio review', ['mode', 'group', 'unit']
)


def cover(uid: str) -> tuple[str, tuple | None]:
    """(cover group, signed claim), or ('not_covered', None). Raises GoAdmissionUnavailable on an unresolved answer."""
    period = datetime.now(timezone.utc).strftime('%Y-%m')  # before the usage read; workerd refuses another month
    allowance = resolve_transcription_allowance(uid, omi_funded=True, provision_subscription=False)
    if allowance.reason in TRANSCRIPTION_ALLOWANCE_TRANSIENT_REASONS:
        raise GoAdmissionUnavailable('allowance unresolved')
    remaining = allowance.remaining_seconds
    if not allowance.managed or (remaining is not None and remaining <= 0):
        return 'not_covered', None
    if remaining is None:
        return _group(uid, allowance.reason), ('funded', period)
    if allowance.reason == support_credit.REASON:
        return 'support_credit', (remaining, period)
    if allowance.limit_seconds == transcription_allowance_seconds(PlanType.basic):
        return 'not_covered', None
    return 'metered_plan', (remaining, period)


def _group(uid: str, reason: str) -> str:
    """A reporting label only; the allowance already decided the cover."""
    if reason != 'plan_unlimited':
        return reason
    plan = users_db.get_user_valid_subscription(uid, provision=False)
    if getattr(plan, 'prepaid', None):
        return 'prepaid'
    billed = getattr(plan, 'provider', None) or getattr(plan, 'stripe_subscription_id', None)
    return 'billed' if billed else 'granted'


def _release(uid: str, key: str, claim: tuple | None, *, dry_run: bool = False) -> dict | None:
    reply = go_session.release_paid_held(uid, key, timeout=CALL_TIMEOUT_SECONDS, dry_run=dry_run, grant=claim)
    if claim is not None and reply is not None and reply['state'] == 'unpaid':
        # The month turned, or this workerd does not read the claim yet.
        raise GoAdmissionUnavailable('allowance claim not accepted')
    return reply


def _released_key(now: float) -> str:
    return f'go_cover_released:{int(now // 86400)}'


def _day_open(now: float) -> bool:
    return int(redis_db.r.get(_released_key(now)) or 0) < DAILY_SECONDS


def _count_released(now: float, reply: dict | None) -> None:
    if reply and reply['seconds'] > 0:
        redis_db.r.incrby(_released_key(now), int(reply['seconds']))
        redis_db.r.expire(_released_key(now), 2 * 86400)


def _answer_intent(uid: str, key: str) -> dict | None:
    if not kill_switch(SWITCH, log=False):
        return _release(uid, key, None)
    group, claim = cover(uid)
    return None if claim is None else _release(uid, key, claim)


def reconcile(limit: int = 4) -> int:
    """Answer owed releases that are due, then review one page of owners. Returns how many intents were answered."""
    if not session_log_configured():
        return 0
    now = time.time()
    answered = 0
    for snapshot in store.due(now, limit):
        row = snapshot.to_dict() or {}
        uid, key, armed_at = row.get('uid'), row.get('key'), row.get('armed_at')
        attempts = int(row.get('attempts') or 0) + 1
        if not uid or not key or armed_at is None or now - armed_at.timestamp() > GIVE_UP_SECONDS:
            logger.error('event=go_paid_release outcome=gave_up uid=%s attempts=%d', uid, attempts - 1)
            _fallback('none', 'delivery_expired', 'exhausted')
            store.finish(snapshot)
            continue
        try:
            if not _day_open(now):
                store.defer(snapshot, due_at=now + MAX_RETRY_WAIT_SECONDS, attempts=attempts - 1)
                continue
            reply = _answer_intent(uid, key)
            _count_released(now, reply)
        except Exception as error:  # noqa: BLE001 - one owner must not stop the rest; the intent stays
            logger.warning('event=go_paid_release outcome=unavailable uid=%s error=%s', uid, type(error).__name__)
            if attempts == 1:
                _fallback('reconcile', 'unavailable', 'degraded')
            wait = min(RETRY_AFTER_SECONDS * 2**attempts, MAX_RETRY_WAIT_SECONDS)
            store.defer(snapshot, due_at=now + wait, attempts=attempts)
            continue
        answered += 1
        state = reply['state'] if reply else 'nothing_owed'
        logger.info('event=go_paid_release outcome=%s uid=%s chunks=%d', state, uid, reply['chunks'] if reply else 0)
        if reply and reply['seconds'] > 0 and reply.get('over_limit'):
            # One call releases 8 h at most. Ask for the rest when workerd has worked through these.
            store.defer(snapshot, due_at=now + reply['seconds'] / RELEASE_RATE, attempts=0, key=store.new_key())
        else:
            store.finish(snapshot)
    try:
        review(now)
    except Exception as error:  # noqa: BLE001 - the next tick resumes at the same cursor
        logger.warning('event=go_cover_review outcome=unavailable error=%s', type(error).__name__)
    return answered


def _fallback(to_mode: str, reason: str, outcome: str) -> None:
    record_fallback(
        component='audio_custody', from_mode='reconcile', to_mode=to_mode, reason=reason, outcome=outcome, log=logger
    )


def review(now: float) -> None:
    """Resolve one page of owners at risk and release what is covered. A dry run while the switch is off."""
    state = json.loads(redis_db.r.get(REVIEW_STATE) or '{}')
    if now < state.get('next_at', 0):
        return
    started = state.setdefault('started', int(now))
    totals = Tally(state.get('totals'))
    enabled = kill_switch(SWITCH, log=False)
    allowed = {name.strip() for name in os.getenv(GROUPS_ENV, '').split(',') if name.strip()}
    owners = go_session.cover_due(state.get('after', ''), REVIEW_PAGE)
    for uid in owners:
        state['after'] = uid
        try:
            group, claim = cover(uid)
            if claim is None:
                totals['not_covered owners'] += 1
                continue
            apply = enabled and (not allowed or group in allowed) and _day_open(now)
            reply = _release(uid, f'cover-review:{started}', claim, dry_run=not apply)
        except Exception as error:  # noqa: BLE001 - one owner must not stop the rest; the next review retries
            logger.warning('event=go_cover_review outcome=owner_failed uid=%s error=%s', uid, type(error).__name__)
            totals['failed owners'] += 1
            continue
        if not reply:
            continue
        mode = 'release' if apply else 'dry_run'
        counts = {'owners': 1, 'seconds': int(reply['seconds'])}
        counts |= {unit: reply.get(unit, 0) for unit in ('held', 'reopened', 'over_limit', 'no_audio', 'blocked')}
        for unit, count in counts.items():
            totals[f'{mode} {group} {unit}'] += count
            REVIEWED.labels(mode=mode, group=group, unit=unit).inc(count)
        if apply:
            _count_released(now, reply)
    if len(owners) < REVIEW_PAGE:
        logger.info('event=go_cover_review outcome=complete totals=%s', json.dumps(totals, sort_keys=True))
        state = {'next_at': now + REVIEW_EVERY_SECONDS}
    else:
        state['totals'] = totals
    redis_db.r.set(REVIEW_STATE, json.dumps(state), ex=2 * 86400)
