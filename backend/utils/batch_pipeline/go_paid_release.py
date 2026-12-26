"""Release Go-held audio of owners whose cloud transcription is covered.

workerd holds a chunk at admission when the owner is not covered, and fails it six days
later; its stored copy lives on until the bucket deletes it by age.
``resolve_transcription_allowance`` is the one answer to who is covered. This signs that
answer as an upload's is signed, and workerd obeys it: everything when there is no limit,
otherwise the oldest audio that fits. The Free plan's monthly minutes are not cover: that
audio waits for the owner's own Process choice.

``reconcile`` runs every minute under one lease and does two things:
- answers each release owed by a saved plan or grant (``database.go_paid_release``);
- reviews, at least four times a day, the owners whose held audio expires within a day or already
  expired and is still stored, so a writer that never asked cannot lose it.
"""

from collections import Counter
from collections.abc import Callable
from datetime import datetime, timezone
from functools import partial
import json
import logging
import time
from typing import Any

from config.go_batch import session_log_configured
from config.policy.kill_switches import kill_switch
from database import go_paid_release as store
from database import redis_db
from models.users import PlanType
from utils import support_credit
from utils.batch_pipeline import go_session
from utils.batch_pipeline.go_session_intake import signed_allowance
from utils.batch_pipeline.go_transport import GoAdmissionUnavailable
from utils.observability.fallback import record_fallback
from utils.subscription import resolve_transcription_allowance, transcription_allowance_seconds

logger = logging.getLogger(__name__)

SWITCH = 'BATCH_GO_COVER_RELEASE_ENABLED'
CALL_TIMEOUT_SECONDS = 5
RETRY_AFTER_SECONDS = 120
MAX_RETRY_WAIT_SECONDS = 3600
RECONCILE_INTERVAL_SECONDS = 60
# workerd's PaidReleaseRate: seconds of released audio it makes claimable per second.
RELEASE_RATE = 4
# workerd's CoverReleaseSeconds: the most audio one call releases.
CALL_SECONDS = 8 * 3600
# workerd fails a held chunk 6 days after staging. The review recovers what an intent could not.
GIVE_UP_SECONDS = 6 * 24 * 3600

REVIEW_STATE = 'go_cover_review'
REVIEW_EVERY_SECONDS = 6 * 3600
REVIEW_PAGE = 25
# workerd reads every chunk of the owners it looks at, so it looks at few at a time.
REVIEW_LIST_OWNERS = 50
REVIEW_LIST_CALLS = 4
REVIEW_TRIES = 5
# Audio released per UTC day by plan saves and the review together. One workerd call releases at
# most 8 h, so a day stays under 108 h: $13 if every hour went to the dearest vendor at $0.12.
# Past it, or while Redis cannot say, releases wait; the audio stays held or stored meanwhile.
DAILY_SECONDS = 100 * 3600
# The review stops here, so its backlog cannot make someone who has just paid wait for the next day.
REVIEW_DAILY_SECONDS = 70 * 3600


def cover(uid: str) -> tuple | None:
    """The claim to sign for a covered owner, or None. Raises GoAdmissionUnavailable on an unresolved answer."""
    period = datetime.now(timezone.utc).strftime('%Y-%m')  # before the usage read, as an upload's is
    allowance = resolve_transcription_allowance(uid, omi_funded=True, provision_subscription=False)
    finite = allowance.managed and allowance.remaining_seconds is not None
    if finite and allowance.reason != support_credit.REASON:
        if allowance.limit_seconds == transcription_allowance_seconds(PlanType.basic):
            return None  # the Free plan's own minutes
    claim = signed_allowance(allowance, period)
    return claim if claim[0] else None


def _release(uid: str, key: str, claim: tuple | None, *, dry_run: bool = False) -> dict | None:
    reply = go_session.release_paid_held(uid, key, timeout=CALL_TIMEOUT_SECONDS, dry_run=dry_run, grant=claim)
    if claim is not None and reply is not None and reply['state'] == 'unpaid':
        # The month turned, or this workerd does not read the claim yet.
        raise GoAdmissionUnavailable('allowance claim not accepted')
    return reply


def _released_key(now: float) -> str:
    return f'go_cover_released:{int(now // 86400)}'


def _day_open(now: float, bound: int) -> bool:
    return int(redis_db.r.get(_released_key(now)) or 0) < bound


def _repeated(reply: dict) -> bool:
    """A key whose first answer was lost gets that answer's state again, without its counts."""
    return reply['state'] == 'processing' and reply['chunks'] == 0


def _released_seconds(reply: dict | None) -> float:
    if not reply:
        return 0
    return CALL_SECONDS if _repeated(reply) else reply['seconds']


def _booked(now: float, release: Callable[[], dict | None]) -> dict | None:
    """Count the most one call can release before asking, then give back what it did not.

    Nothing is released while Redis cannot count it. A lost answer is given back here and
    counted in full when its key is asked again.
    """
    booked = _released_key(now)
    redis_db.r.incrby(booked, CALL_SECONDS)
    redis_db.r.expire(booked, 2 * 86400)
    released: float = 0
    try:
        reply = release()
        released = _released_seconds(reply)
        return reply
    finally:
        try:
            redis_db.r.incrby(booked, int(released) - CALL_SECONDS)
        except Exception as error:  # noqa: BLE001 - the day then closes early, never late
            logger.warning('event=go_paid_release outcome=booking_kept error=%s', type(error).__name__)


def _answer_intent(uid: str, key: str) -> dict | None:
    if not kill_switch(SWITCH, log=False):
        return _release(uid, key, None)
    claim = cover(uid)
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
        # The Go key is unique per intent step. If its Firestore defer failed,
        # only the write is owed, even after midnight or when today's budget is full.
        continuation = f'go_cover_continue:{key}'
        try:
            saved = redis_db.r.get(continuation)
            if saved is not None:
                # Ordinary releases have a numeric due time. Comparison retries also carry backoff.
                schedule = json.loads(saved)
                due_at, next_attempts = schedule if isinstance(schedule, list) else (schedule, 0)
                store.defer(snapshot, due_at=due_at, attempts=next_attempts, key=store.new_key())
                answered += 1
                continue
            if not _day_open(now, DAILY_SECONDS):
                store.defer(snapshot, due_at=now + MAX_RETRY_WAIT_SECONDS, attempts=attempts - 1)
                continue
            reply = _booked(now, partial(_answer_intent, uid, key))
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
        seconds = _released_seconds(reply)
        if reply and reply.get('retry_comparison') is True:
            # A complete read is still owed even when no audio could be released.
            wait = max(seconds / RELEASE_RATE, min(RETRY_AFTER_SECONDS * 2**attempts, MAX_RETRY_WAIT_SECONDS))
            next_attempts = attempts
        elif reply and (seconds > 0 or reply.get('already_recorded')) and (reply.get('over_limit') or _repeated(reply)):
            wait = seconds / RELEASE_RATE
            next_attempts = 0
        else:
            store.finish(snapshot)
            continue

        # Save only the schedule before advancing the durable intent. A failed
        # write must not cause another booking or restart comparison backoff.
        due_at = now + wait
        try:
            marker = json.dumps([due_at, next_attempts] if next_attempts else due_at)
            redis_db.r.set(continuation, marker, ex=GIVE_UP_SECONDS)
        except Exception as error:  # noqa: BLE001 - still advance the durable intent if Redis went away
            logger.warning('event=go_paid_release outcome=continuation_unavailable error=%s', type(error).__name__)
            _fallback('reconcile', 'unavailable', 'degraded')
        store.defer(snapshot, due_at=due_at, attempts=next_attempts, key=store.new_key())
    try:
        review(now)
    except Exception as error:  # noqa: BLE001 - the next tick resumes at the same owner
        logger.warning('event=go_cover_review outcome=unavailable error=%s', type(error).__name__)
    return answered


def _fallback(to_mode: str, reason: str, outcome: str) -> None:
    record_fallback(
        component='audio_custody', from_mode='reconcile', to_mode=to_mode, reason=reason, outcome=outcome, log=logger
    )


def review(now: float) -> None:
    """Resolve one page of owners at risk and release what is covered. A dry run while the switch is off.

    workerd first walks every owner in pages; those at risk are then answered oldest audio first.
    Redis keeps the place in both. An owner that fails is asked again first on the next ticks: the
    list is oldest first, so nobody behind it is more urgent. After that it goes round again at the end.
    """
    state: dict[str, Any] = json.loads(redis_db.r.get(REVIEW_STATE) or '{}')
    if now < state.get('next_at', 0):
        return
    if 'started' not in state:
        state = {'started': int(now), 'after': '', 'found': [], 'failed': [], 'tries': 0, 'totals': {}}
    if 'owners' not in state:
        for _ in range(REVIEW_LIST_CALLS):
            found, state['after'] = go_session.cover_due(state['after'], REVIEW_LIST_OWNERS)
            state['found'] += found
            if not state['after']:
                state['owners'] = [uid for _oldest, uid in sorted(state.pop('found'))]
                break
            _save_review(state)
        else:
            return
    enabled = kill_switch(SWITCH, log=False)
    totals: Counter[str] = Counter(state['totals'])
    page = 0
    while state['owners'] and page < REVIEW_PAGE and (not enabled or _day_open(now, REVIEW_DAILY_SECONDS)):
        page += 1
        uid = state['owners'].pop(0)
        totals['owners'] += 1
        try:
            claim = cover(uid)
            reply = None
            if claim is not None:
                release = partial(_release, uid, f'cover-review:{state["started"]}', claim, dry_run=not enabled)
                reply = _booked(now, release) if enabled else release()
        except Exception as error:  # noqa: BLE001 - one owner must not stop the rest for long
            logger.warning('event=go_cover_review outcome=owner_failed error=%s', type(error).__name__)
            totals['failed'] += 1
            state['in_a_row'] = state.get('in_a_row', 0) + 1
            if state['tries'] == 0 and state['in_a_row'] < REVIEW_TRIES:
                state['owners'].insert(0, uid)
                break
            state['in_a_row'] = 0
            state['failed'].append(uid)
            continue
        state['in_a_row'] = 0
        if not reply:
            continue
        totals['covered'] += 1
        for unit in ('chunks', 'seconds', 'reopened', 'over_limit', 'already_recorded'):
            totals[unit] += int(reply.get(unit, 0))
        if enabled and (reply['chunks'] or reply.get('already_recorded')) and reply.get('over_limit'):
            state['partial'] = True
    state['totals'] = totals
    if not state['owners'] and state['failed'] and state['tries'] < REVIEW_TRIES:
        state.update(owners=state['failed'], failed=[], tries=state['tries'] + 1)
    elif not state['owners']:
        totals['failed_remaining'] = len(state['failed'])
        mode = 'release' if enabled else 'dry_run'
        logger.info(
            'event=go_cover_review outcome=complete mode=%s totals=%s', mode, json.dumps(totals, sort_keys=True)
        )
        # One call releases 8 h at most. Look again once workerd has worked through those.
        wait = CALL_SECONDS / RELEASE_RATE if state.get('partial') else REVIEW_EVERY_SECONDS
        state = {'next_at': now + wait}
    _save_review(state)


def _save_review(state: dict[str, Any]) -> None:
    redis_db.r.set(REVIEW_STATE, json.dumps(state), ex=2 * 86400)
