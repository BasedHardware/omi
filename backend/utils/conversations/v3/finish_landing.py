"""An expiring Redis hint for the earliest manual End waiting on batch speech."""

import logging
import math
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from config import reliability_experiments
from database.redis_connection import create_bounded_redis_client
from utils.conversations.v3 import metrics, policy
from utils.observability.fallback import record_fallback
from utils.sync.stage import redis_key

logger = logging.getLogger(__name__)

MEASUREMENT_WINDOW = timedelta(minutes=15)
ARM_FIELD = b''  # Firestore recording ids are nonempty.
FLAG = reliability_experiments.MANUAL_END_LANDING_WAKE_FLAG_KEY


def enabled(uid: str) -> bool:
    return reliability_experiments.enabled(FLAG, uid)


def measuring() -> bool:
    """True while the experiment runs: an active flag-store rule (any percentage) or a local override.

    Both arms touch Redis only then, so deploying with no rule, or after the rule is deleted at the end of
    the rollout, adds no Redis calls to the builder or the batch projector.
    """
    names = reliability_experiments.selected()
    if FLAG in names or 'all' in names:
        return True
    try:
        # Imported here: the flag store pulls in Firestore query types, and many routers import this module.
        from utils import omi_flags

        rule = omi_flags.snapshot().rules.get(FLAG)
    except Exception:
        return False
    return rule is not None and rule.active


@lru_cache(maxsize=1)
def _redis():
    return create_bounded_redis_client(0.5)


def _key(uid: str) -> str:
    return redis_key(f'v3_finish_landing:{uid}')


def record_error(outcome: str, error: Exception) -> None:
    metrics.safe_metric(lambda: metrics.FINISH_LANDING_WAKES.labels(outcome).inc())
    logger.warning('event=v3_finish_landing outcome=%s exception_type=%s', outcome, type(error).__name__)
    record_fallback(
        component='conversations_v3',
        from_mode='finish_landing',
        to_mode='timed_wake',
        reason='enqueue_failed' if outcome == 'dispatch_error' else 'other',
        outcome='degraded',
    )


def _measurement_key(uid: str, finishing_id: str) -> str:
    return redis_key(f'v3_finish_landing_measurement:{uid}:{finishing_id}')


def arm(uid: str, finishing_id: str, until: datetime, awaited: tuple[str, ...]) -> None:
    """Register the earliest hold in either arm. Only treatment dispatches on landing."""
    if not measuring():
        return
    now = datetime.now(timezone.utc)
    ttl = math.ceil(min(until - now, policy.FINISH_WAIT).total_seconds())
    if ttl <= 0:
        return
    arm_name = metrics.experiment_arm(FLAG, uid)
    try:
        key = _key(uid)
        measurement = _measurement_key(uid, finishing_id)
        with _redis().pipeline(transaction=True) as pipe:
            pipe.hsetnx(measurement, ARM_FIELD, arm_name)
            # Keep the union: a later pass may wait on fewer recordings after some speech lands.
            for rid in awaited:
                pipe.hsetnx(measurement, rid, '')
            pipe.expire(measurement, int(MEASUREMENT_WINDOW.total_seconds()))
            pipe.delete(key).hset(key, mapping=dict.fromkeys(awaited, finishing_id)).expire(key, ttl)
            first, *_ = pipe.execute()
        if first:
            metrics.safe_metric(lambda: metrics.FINISH_LANDING_HELD_CUTS.labels(arm_name).inc())
    except Exception as error:
        record_error('arm_error', error)


def landed(uid: str, recording_id: str, landed_at: datetime) -> str | None:
    """Keep the first committed speech stamp in both arms, and signal only the last landing."""
    try:
        key = _key(uid)
        with _redis().pipeline(transaction=True) as pipe:
            cut, removed, remaining = pipe.hget(key, recording_id).hdel(key, recording_id).hlen(key).execute()
    except Exception as error:
        record_error('signal_error', error)
        return None
    if not removed:
        return None
    cut = cut.decode()
    # A telemetry error must not suppress the wake. The builder can still read revision one.
    try:
        measurement = _measurement_key(uid, cut)
        with _redis().pipeline(transaction=True) as pipe:
            pipe.hset(measurement, recording_id, landed_at.isoformat())
            pipe.expire(measurement, int(MEASUREMENT_WINDOW.total_seconds()))
            pipe.execute()
    except Exception as error:
        _measurement_error(error)
    if remaining:
        metrics.safe_metric(lambda: metrics.FINISH_LANDING_WAKES.labels('waiting').inc())
        return None
    return cut


def _measurement_error(error):
    metrics.safe_metric(lambda: metrics.FINISH_LANDING_WAKES.labels('measurement_error').inc())
    logger.warning('event=v3_finish_landing outcome=measurement_error exception_type=%s', type(error).__name__)


def observe_release(uid, cuts, recordings, now):
    """Consume each applied cut once, after its builder commit, using the pass's snapshot clock."""
    if not measuring():
        return
    try:
        for finishing_id, cut in dict(cuts).items():
            if not timedelta(0) <= now - cut <= MEASUREMENT_WINDOW:
                continue
            measurement = _measurement_key(uid, finishing_id)
            with _redis().pipeline(transaction=True) as pipe:
                # Claim the sample atomically. Late callbacks cannot restore the arm field.
                held, claimed = pipe.hgetall(measurement).hdel(measurement, ARM_FIELD).execute()
            if not claimed:
                continue
            arm_name = held.pop(ARM_FIELD).decode()
            # Empty, failed or missing projections and stamps newer than the snapshot are censored.
            stamps = [
                landed_at
                for rid, stamp in held.items()
                if (landed_at := _landing_stamp(rid, stamp, recordings)) is not None
                and timedelta(0) <= now - landed_at <= MEASUREMENT_WINDOW
            ]
            if stamps and len(stamps) == len(held):
                seconds = (now - max(stamps)).total_seconds()
                metrics.safe_metric(lambda: metrics.FINISH_LANDING_TO_RELEASE.labels(arm_name).observe(seconds))
    except Exception as error:
        _measurement_error(error)


def _landing_stamp(rid, stamp, recordings):
    if stamp:
        return datetime.fromisoformat(stamp.decode())
    # The projector callback can race the builder. Only revision one still carries the first landing.
    recording = recordings.get(rid.decode(), {})
    if recording.get('record_projection_revision') == 1:
        result = recording.get(metrics.SPEECH_LANDED_FIELD)
        if isinstance(result, datetime) and result.tzinfo is not None:
            return result
    return None


def observe_builder_run(landed_at: datetime | None) -> None:
    if landed_at is not None:
        lag = (datetime.now(timezone.utc) - landed_at).total_seconds()
        if -5 <= lag <= policy.FINISH_WAIT.total_seconds():
            metrics.safe_metric(lambda: metrics.FINISH_LANDING_TO_BUILDER.observe(max(0, lag)))
