"""Release Go-held audio of owners whose cloud transcription is covered.

workerd holds a chunk at admission when the owner is not covered, and fails it six days
later; its stored copy lives on until the bucket deletes it by age.
``resolve_transcription_allowance`` is the one answer to who is covered. This signs that
answer as an upload's is signed, and workerd obeys it: everything when there is no limit,
otherwise the oldest audio that fits. The Free plan's monthly minutes are not cover: that
audio waits for the owner's own Process choice.

``reconcile`` runs every minute under one lease and does two things:
- answers each release owed by a saved plan or grant (``database.go_paid_release``);
- reviews, four times a day, the owners whose held audio expires within a day or already
  expired and is still stored, so a writer that never asked cannot lose it.
"""

from collections import Counter
from datetime import datetime, timezone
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
# workerd fails a held chunk 6 days after staging. The review recovers what an intent could not.
GIVE_UP_SECONDS = 6 * 24 * 3600

REVIEW_STATE = 'go_cover_review'
REVIEW_EVERY_SECONDS = 6 * 3600
REVIEW_OWNERS = 5000
REVIEW_PAGE = 25
# Audio released per UTC day by plan saves and the review together. One workerd call releases at
# most 8 h, so a day stays under 108 h: $13 if every hour went to the dearest vendor at $0.12.
# Past it, releases wait for the next day; the audio stays held or stored meanwhile.
DAILY_SECONDS = 100 * 3600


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


def _day_open(now: float) -> bool:
    try:
        return int(redis_db.r.get(_released_key(now)) or 0) < DAILY_SECONDS
    except Exception as error:  # noqa: BLE001 - the bound is a cost guard; an outage must not hold covered audio
        logger.warning('event=go_paid_release outcome=bound_unread error=%s', type(error).__name__)
        return True


def _count_released(now: float, reply: dict | None) -> None:
    if not reply or reply['seconds'] <= 0:
        return
    try:
        redis_db.r.incrby(_released_key(now), int(reply['seconds']))
        redis_db.r.expire(_released_key(now), 2 * 86400)
    except Exception as error:  # noqa: BLE001 - the release is done; only the bound's count is lost
        logger.warning('event=go_paid_release outcome=bound_unwritten error=%s', type(error).__name__)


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
        if not _day_open(now):
            store.defer(snapshot, due_at=now + MAX_RETRY_WAIT_SECONDS, attempts=attempts - 1)
            continue
        try:
            reply = _answer_intent(uid, key)
        except Exception as error:  # noqa: BLE001 - one owner must not stop the rest; the intent stays
            logger.warning('event=go_paid_release outcome=unavailable uid=%s error=%s', uid, type(error).__name__)
            if attempts == 1:
                _fallback('reconcile', 'unavailable', 'degraded')
            wait = min(RETRY_AFTER_SECONDS * 2**attempts, MAX_RETRY_WAIT_SECONDS)
            store.defer(snapshot, due_at=now + wait, attempts=attempts)
            continue
        _count_released(now, reply)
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
    except Exception as error:  # noqa: BLE001 - the next tick resumes at the same owner
        logger.warning('event=go_cover_review outcome=unavailable error=%s', type(error).__name__)
    return answered


def _fallback(to_mode: str, reason: str, outcome: str) -> None:
    record_fallback(
        component='audio_custody', from_mode='reconcile', to_mode=to_mode, reason=reason, outcome=outcome, log=logger
    )


def review(now: float) -> None:
    """Resolve one page of owners at risk and release what is covered. A dry run while the switch is off.

    workerd lists the owners once per review, oldest audio first. Redis keeps the ones still to do.
    """
    state: dict[str, Any] = json.loads(redis_db.r.get(REVIEW_STATE) or '{}')
    if now < state.get('next_at', 0):
        return
    if 'owners' not in state:
        state = {'started': int(now), 'owners': go_session.cover_due(REVIEW_OWNERS), 'totals': {}}
        if len(state['owners']) == REVIEW_OWNERS:
            logger.error('event=go_cover_review outcome=truncated owners=%d', REVIEW_OWNERS)
    enabled = kill_switch(SWITCH, log=False)
    totals: Counter[str] = Counter(state['totals'])
    page = 0
    while state['owners'] and page < REVIEW_PAGE and (not enabled or _day_open(now)):
        page += 1
        uid = state['owners'].pop(0)
        totals['owners'] += 1
        try:
            claim = cover(uid)
            reply = None
            if claim is not None:
                reply = _release(uid, f'cover-review:{state["started"]}', claim, dry_run=not enabled)
        except Exception as error:  # noqa: BLE001 - one owner must not stop the rest; the next review retries
            logger.warning('event=go_cover_review outcome=owner_failed uid=%s error=%s', uid, type(error).__name__)
            totals['failed'] += 1
            continue
        if not reply:
            continue
        totals['covered'] += 1
        for unit in ('chunks', 'seconds', 'reopened', 'over_limit'):
            totals[unit] += int(reply.get(unit, 0))
        if enabled:
            _count_released(now, reply)
    state['totals'] = totals
    if not state['owners']:
        mode = 'release' if enabled else 'dry_run'
        logger.info(
            'event=go_cover_review outcome=complete mode=%s totals=%s', mode, json.dumps(totals, sort_keys=True)
        )
        state = {'next_at': now + REVIEW_EVERY_SECONDS}
    redis_db.r.set(REVIEW_STATE, json.dumps(state), ex=2 * 86400)
