"""Release a newly paid owner's parked Go chunks through workerd's ProcessHeld (F6).

workerd parks a free owner's chunks at admission and re-checks the plan only for new
chunks, so paying never released the parked ones. Once a paid plan is saved, this asks
workerd to release them. workerd reads the plan itself, releases only when it sees the
owner as paid (a trial included), paces the release, and keys it so a retry releases
nothing twice.

Billing never fails on it and waits at most one bounded Firestore write: ``after_paid_save``
records a durable intent, never raises, and tries workerd in the background with a short
timeout. A failed or lost attempt leaves the intent to the backend's Go notice reconciler
(``reconcile``).
"""

from concurrent.futures import Future
import hashlib
import logging
import time

from config.go_batch import session_log_configured
from database import go_paid_release as store
from database import users as users_db
from utils.batch_pipeline import go_session
from utils.batch_pipeline.go_transport import GoAdmissionUnavailable
from utils.executors import db_executor, submit_with_context
from utils.observability.fallback import record_fallback
from utils.subscription import is_paid_plan

logger = logging.getLogger(__name__)

INLINE_TIMEOUT_SECONDS = 5
# The inline attempt gets the first try; the reconciler only picks a row up after this.
RETRY_AFTER_SECONDS = 120
MAX_RETRY_WAIT_SECONDS = 3600
RECONCILE_INTERVAL_SECONDS = 60
# workerd fails a parked chunk 6 days after staging, so a release owed longer finds nothing.
GIVE_UP_SECONDS = 6 * 24 * 3600
_MAX_KEY = 256


def paid_for_workerd(subscription, now: float) -> bool:
    """workerd's PlanReader rule: a paid plan whose stored period has not ended, whatever its status."""
    return subscription is not None and is_paid_plan(subscription.plan) and (subscription.current_period_end or 0) > now


def became_paid(previous, current, now: float) -> bool:
    return paid_for_workerd(current, now) and not paid_for_workerd(previous, now)


def stored_plan(uid: str):
    """The plan workerd reads, users/{uid}.subscription with no promotion; None when unreadable. Never raises.

    None reads as unpaid, so a failed read can only add a keyed, idempotent release call.
    """
    try:
        return users_db.get_existing_user_subscription(uid)
    except Exception as error:  # noqa: BLE001 - billing must never fail on a release
        logger.warning('event=go_paid_release outcome=plan_unread uid=%s exception_type=%s', uid, type(error).__name__)
        record_fallback(
            component='audio_custody',
            from_mode='stored_plan',
            to_mode='assume_unpaid',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )
        return None


def release_key(source: str) -> str:
    key = f'paid-release:{source}'
    if len(key) > _MAX_KEY:
        key = 'paid-release:' + hashlib.sha256(source.encode()).hexdigest()
    return key


def _settle_parked(uid: str) -> None:
    from utils.batch_pipeline import parked_settle

    parked_settle.settle_owner(uid)


def _queue_parked_settle(uid: str) -> None:
    """Python's parked uploads are settled now that the owner pays (SCA-6641). Best effort; never raises."""
    try:
        submit_with_context(db_executor, _settle_parked, uid)
    except Exception as error:  # noqa: BLE001 - billing must never fail on a settlement
        logger.warning('event=batch_parked_settle outcome=not_queued exception_type=%s', type(error).__name__)


def after_paid_save(uid: str, source: str, previous, current) -> Future | None:
    """Call after a subscription write; never raises.

    When the write made the owner paid, record the owed release (one Firestore create, 3 s
    timeout) and start the first attempt in the background. Returns that attempt, or None
    when nothing is owed. The webhooks drop it; the backfill waits on it.
    """
    armed = False
    try:
        now = time.time()
        if not uid or not became_paid(previous, current, now):
            return None
        _queue_parked_settle(uid)
        if not session_log_configured():
            return None
        key = release_key(source)
        try:
            store.arm(uid, key, now=now, due_at=now + RETRY_AFTER_SECONDS)
            armed = True
        except Exception as error:  # noqa: BLE001 - the attempt still runs without the intent
            logger.warning(
                'event=go_paid_release outcome=arm_failed uid=%s exception_type=%s', uid, type(error).__name__
            )
        return submit_with_context(db_executor, first_attempt, uid, key, armed)
    except Exception as error:  # noqa: BLE001 - billing must never fail on a release
        logger.warning('event=go_paid_release outcome=not_queued uid=%s exception_type=%s', uid, type(error).__name__)
        record_fallback(
            component='audio_custody',
            from_mode='inline',
            to_mode='reconcile' if armed else 'none',
            reason='enqueue_failed',
            outcome='degraded' if armed else 'exhausted',
            log=logger,
        )
        return None


def _attempt(uid: str, key: str, timeout: float) -> tuple[str | None, dict | None]:
    """(None, workerd's reply, None once erased) when workerd answered for good; else (bounded reason, None)."""
    try:
        reply = go_session.release_paid_held(uid, key, timeout=timeout)
    except GoAdmissionUnavailable as error:
        reason = getattr(error, 'reason', None)
        logger.warning('event=go_paid_release outcome=unavailable uid=%s reason=%s', uid, reason)
        return ('timeout' if reason == 'timeout' else 'unavailable'), None
    if reply is None:
        logger.info('event=go_paid_release outcome=erased uid=%s', uid)
    else:
        logger.info(
            'event=go_paid_release outcome=%s uid=%s chunks=%d seconds=%.0f',
            reply['state'],
            uid,
            reply['chunks'],
            reply['seconds'],
        )
    return None, reply


def first_attempt(uid: str, key: str, armed: bool) -> tuple[str | None, dict | None]:
    """Background: try workerd once and settle the intent on an answer. Returns _attempt's result."""
    failure, reply = _attempt(uid, key, INLINE_TIMEOUT_SECONDS)
    if failure is not None:
        record_fallback(
            component='audio_custody',
            from_mode='inline',
            to_mode='reconcile' if armed else 'none',
            reason=failure,
            outcome='degraded' if armed else 'exhausted',
            log=logger,
        )
        return failure, None
    if armed:
        try:
            store.settle(uid, key)
        except Exception as error:  # noqa: BLE001 - a leftover row only repeats an idempotent call
            logger.warning(
                'event=go_paid_release outcome=settle_failed uid=%s exception_type=%s', uid, type(error).__name__
            )
    return None, reply


def reconcile(limit: int = 4) -> int:
    """Retry owed releases that are due. Returns how many workerd answered."""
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
            record_fallback(
                component='audio_custody',
                from_mode='reconcile',
                to_mode='none',
                reason='delivery_expired',
                outcome='exhausted',
                log=logger,
            )
            store.finish(snapshot)
            continue
        failure, _ = _attempt(uid, key, INLINE_TIMEOUT_SECONDS)
        if failure is None:
            answered += 1
            record_fallback(
                component='audio_custody',
                from_mode='inline',
                to_mode='reconcile',
                reason='unavailable',
                outcome='recovered',
                log=logger,
            )
            store.finish(snapshot)
        else:
            wait = min(RETRY_AFTER_SECONDS * 2**attempts, MAX_RETRY_WAIT_SECONDS)
            store.defer(snapshot, due_at=now + wait, attempts=attempts)
    return answered
