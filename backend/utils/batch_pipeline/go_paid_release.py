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
from datetime import datetime, timezone
import hashlib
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


def _answer_intent(uid: str, key: str) -> dict | None:
    if not kill_switch(SWITCH, log=False):
        return _release(uid, key, None)
    claim = cover(uid)
    return None if claim is None else _release(uid, key, claim)


# Each intent step or review owner owns one reservation. A pending booking
# can ask Go again under the same key. A settled one returns its receipt.
RESERVE_STEP = """
local saved = redis.call('GET', KEYS[2])
if saved == KEYS[1] then return 'reserved' end
if saved and not string.find(saved, '^go_cover_released:') then return saved end
if tonumber(redis.call('GET', KEYS[1]) or '0') >= tonumber(ARGV[1]) then return 'full' end
-- A pending key may never have reached Go. Move its reservation under
-- today's cap before asking. Supply the previous counter explicitly.
if saved and saved ~= KEYS[3] then return saved end
if saved and redis.call('EXISTS', saved) == 1 then
    redis.call('DECRBY', KEYS[3], ARGV[2])
end
redis.call('INCRBY', KEYS[1], ARGV[2])
redis.call('EXPIRE', KEYS[1], 172800)
redis.call('SET', KEYS[2], KEYS[1], 'EX', ARGV[3])
return saved and 'moved' or 'reserved'
"""

# Refund and receipt are one operation. Retrying an unacknowledged write
# cannot refund twice. An unanswered call leaves no receipt.
SETTLE_STEP = """
if redis.call('GET', KEYS[2]) ~= KEYS[1] then return 0 end
if ARGV[2] == '' then
    redis.call('DEL', KEYS[2])
else
    redis.call('SET', KEYS[2], ARGV[2], 'EX', ARGV[3])
end
-- A count-free repeat belongs to the original day. Do not recreate expired counters.
if KEYS[3] then
    redis.call('DECRBY', KEYS[1], ARGV[4])
    if redis.call('EXISTS', KEYS[3]) == 1 then redis.call('INCRBY', KEYS[3], ARGV[4]) end
else
    redis.call('INCRBY', KEYS[1], ARGV[1])
end
return 1
"""


def _schedule(now: float, attempts: int, reply: dict | None) -> tuple[float, int] | None:
    seconds = _released_seconds(reply)
    if reply and reply.get('retry_comparison') is True:
        wait = max(seconds / RELEASE_RATE, min(RETRY_AFTER_SECONDS * 2**attempts, MAX_RETRY_WAIT_SECONDS))
        return now + wait, attempts
    if reply and (seconds > 0 or reply.get('already_recorded')) and (reply.get('over_limit') or _repeated(reply)):
        return now + seconds / RELEASE_RATE, 0
    return None


def _reserve_step(day: str, step: str, bound: int) -> tuple[str, str | None]:
    args = (bound, CALL_SECONDS, GIVE_UP_SECONDS)
    saved = redis_db.r.eval(RESERVE_STEP, 2, day, step, *args)
    if isinstance(saved, bytes):
        saved = saved.decode()
    if not saved.startswith('go_cover_released:'):
        return saved, None
    result = redis_db.r.eval(RESERVE_STEP, 3, day, step, saved, *args)
    if isinstance(result, bytes):
        result = result.decode()
    return ('reserved', saved) if result == 'moved' else (result, None)


def _settle_step(day: str, step: str, seconds: float, receipt: str, repeat_day: str | None = None) -> None:
    keys = (day, step, repeat_day) if repeat_day else (day, step)
    for attempt in range(2):
        try:
            redis_db.r.eval(
                SETTLE_STEP, len(keys), *keys, int(seconds) - CALL_SECONDS, receipt, GIVE_UP_SECONDS, CALL_SECONDS
            )
            return
        except Exception as error:  # noqa: BLE001 - keep the reservation and still attempt Firestore
            if not attempt:
                logger.warning('event=go_paid_release outcome=continuation_unavailable error=%s', type(error).__name__)
                _fallback('reconcile', 'unavailable', 'degraded')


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
        day = _released_key(now)
        step = f'go_cover_continue:{key}'
        try:
            saved, previous_day = _reserve_step(day, step, DAILY_SECONDS)
            if saved == 'full':
                store.defer(snapshot, due_at=now + MAX_RETRY_WAIT_SECONDS, attempts=attempts - 1)
                continue
            if saved == 'reserved':
                try:
                    reply = _answer_intent(uid, key)
                except Exception:
                    if not previous_day:
                        _settle_step(day, step, 0, '')
                    raise
                schedule = _schedule(now, attempts, reply)
                repeat_day = previous_day if reply and _repeated(reply) else None
                _settle_step(day, step, _released_seconds(reply), json.dumps(schedule), repeat_day)
                state = reply['state'] if reply else 'nothing_owed'
                logger.info('event=go_paid_release outcome=%s chunks=%d', state, reply['chunks'] if reply else 0)
            else:
                # Older ordinary continuations stored just the due time.
                schedule = json.loads(saved)
                if isinstance(schedule, (int, float)):
                    schedule = (schedule, 0)
        except Exception as error:  # noqa: BLE001 - one owner must not stop the rest; the intent stays
            logger.warning('event=go_paid_release outcome=unavailable uid=%s error=%s', uid, type(error).__name__)
            if attempts == 1:
                _fallback('reconcile', 'unavailable', 'degraded')
            wait = min(RETRY_AFTER_SECONDS * 2**attempts, MAX_RETRY_WAIT_SECONDS)
            store.defer(snapshot, due_at=now + wait, attempts=attempts)
            continue
        answered += 1
        if schedule is None:
            store.finish(snapshot)
        else:
            due_at, next_attempts = schedule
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


_REVIEW_UNITS = ('chunks', 'seconds', 'reopened', 'over_limit', 'already_recorded')


def _review_owner(now: float, uid: str, key: str, enabled: bool) -> dict | None:
    """Return the counts, or None when the daily limit stops the page."""
    # Workerd scopes this shared review key by owner. Restore a settled
    # owner's counts even if the release consumed their remaining allowance.
    step = f'go_cover_review_step:{key}:{hashlib.sha256(uid.encode()).hexdigest()}'
    if enabled:
        receipt = redis_db.r.get(step)
        if isinstance(receipt, bytes):
            receipt = receipt.decode()
        if receipt and not receipt.startswith('go_cover_released:'):
            return json.loads(receipt)
        if not receipt and not _day_open(now, REVIEW_DAILY_SECONDS):
            return None
    claim = cover(uid)
    if claim is None:
        return {}
    if not enabled:
        return _release(uid, key, claim, dry_run=True) or {}
    day = _released_key(now)
    saved, previous_day = _reserve_step(day, step, REVIEW_DAILY_SECONDS)
    if saved == 'full':
        return None
    if saved != 'reserved':
        return json.loads(saved)
    try:
        reply = _release(uid, key, claim)
    except Exception:
        if not previous_day:
            _settle_step(day, step, 0, '')
        raise
    counts = {unit: reply.get(unit, 0) for unit in _REVIEW_UNITS} if reply else {}
    repeat_day = previous_day if reply and _repeated(reply) else None
    _settle_step(day, step, _released_seconds(reply), json.dumps(counts), repeat_day)
    return counts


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
            asked = state.get('ask', REVIEW_LIST_OWNERS)
            try:
                found, state['after'] = go_session.cover_due(state['after'], asked)
            except Exception:
                # One owner with a lot of audio can outlast the call. Ask for fewer next tick.
                state['ask'] = max(1, asked // 2)
                _save_review(state)
                raise
            state['found'] += found
            state['ask'] = min(REVIEW_LIST_OWNERS, asked * 2)
            if not state['after']:
                state['owners'] = [uid for _oldest, uid in sorted(state.pop('found'))]
                # Pin the review key before releasing even on a single-page walk.
                _save_review(state)
                break
            _save_review(state)
        else:
            return
    enabled = kill_switch(SWITCH, log=False)
    totals: Counter[str] = Counter(state['totals'])
    page = 0
    while state['owners'] and page < REVIEW_PAGE:
        page += 1
        uid = state['owners'].pop(0)
        totals['owners'] += 1
        try:
            reply = _review_owner(now, uid, f'cover-review:{state["started"]}', enabled)
            if reply is None:
                state['owners'].insert(0, uid)
                totals['owners'] -= 1
                break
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
        for unit in _REVIEW_UNITS:
            totals[unit] += int(reply.get(unit, 0))
        if enabled and (reply['chunks'] or reply.get('already_recorded')) and reply.get('over_limit'):
            state['partial'] = True
    state['totals'] = totals
    if not state['owners'] and state['failed'] and state['tries'] < REVIEW_TRIES:
        state.update(owners=state['failed'], failed=[], tries=state['tries'] + 1)
    elif not state['owners']:
        totals['failed_remaining'] = len(state['failed'])
        mode = 'release' if enabled else 'dry_run'
        # One call releases 8 h at most. Look again once workerd has worked through those.
        wait = CALL_SECONDS / RELEASE_RATE if state.get('partial') else REVIEW_EVERY_SECONDS
        _save_review({'next_at': now + wait})
        logger.info(
            'event=go_cover_review outcome=complete mode=%s totals=%s', mode, json.dumps(totals, sort_keys=True)
        )
        return
    _save_review(state)


def _save_review(state: dict[str, Any]) -> None:
    redis_db.r.set(REVIEW_STATE, json.dumps(state), ex=2 * 86400)
