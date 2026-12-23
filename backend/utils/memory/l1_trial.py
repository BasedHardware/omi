"""Shared, time-limited L1 judgement trial. Only Release can issue a permit.

The permit is a Unix start second, also the namespace for counters. Removing
it stops new assignments across workers. No worker can create or renew it.
"""

import hashlib
import logging
from dataclasses import dataclass
from fractions import Fraction
from time import time

from config.memory_l1_admission import memory_l1_judgements_enabled
from config.policy.batch import cohort_bucket
from config.rollout_cohorts import rollout_environment, valid_uid
from database.redis_connection import create_bounded_redis_client
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

DAY = 24 * 60 * 60
MIN_SAMPLE = 100
MAX_CHANGED_INCREASE = Fraction(2, 100)
MIN_SAVE_RATIO = Fraction(80, 100)
LIFETIME = 7 * DAY
SALT = 'memory-l1-judgements-v1'
# Round down to a whole number of the shared 32-bit buckets.
TREATMENT_PERCENT = (2**32 // 20) * 100 / 2**32


@dataclass(frozen=True)
class Assignment:
    start: int
    judged: bool


def _judged(uid: str) -> bool:
    return cohort_bucket(uid, SALT) < TREATMENT_PERCENT


def _permit() -> str:
    return f'{SALT}:{rollout_environment()}:start'


def _active(client, now: int) -> int | None:
    raw = client.get(_permit())
    if raw is None:
        return None
    start = int(raw)
    if raw not in (str(start), str(start).encode()):
        return None
    return start if 0 <= now - start < LIFETIME else None


def _unavailable() -> None:
    record_fallback(
        component='redis_cache', from_mode='l1_trial', to_mode='trial_unavailable', reason='other', outcome='degraded'
    )


def _regressions(treatment: list[int], control: list[int]) -> set[str]:
    """Compare equal-duration, fully observed windows, including users with zero saves."""
    users, saves, changed = treatment
    baseline_users, baseline_saves, baseline_changed = control
    if min(users, baseline_users, baseline_saves) < MIN_SAMPLE:
        return set()
    reasons: set[str] = set()
    if Fraction(saves, users) <= MIN_SAVE_RATIO * Fraction(baseline_saves, baseline_users):
        reasons.add('saves_per_user')
    if (
        saves >= MIN_SAMPLE
        and Fraction(changed, saves) - Fraction(baseline_changed, baseline_saves) >= MAX_CHANGED_INCREASE
    ):
        reasons.add('changed_share')
    return reasons


def _revoke(client, start: int) -> None:
    # An old worker must never revoke a newer permit.
    client.eval(
        "if redis.call('GET',KEYS[1]) == ARGV[1] then return redis.call('DEL',KEYS[1]) end", 1, _permit(), start
    )


def _measurement_failed(start: int | None) -> None:
    _unavailable()
    if start is not None:
        try:
            _revoke(create_bounded_redis_client(0.2), start)
        except Exception:
            logger.warning('event=l1_trial_revoke_unavailable')


def _rollback(client, start: int, now: int) -> bool:
    # Each save gets a full day of follow-up. Require the same signal on two
    # consecutive days, even if workers were idle when the second day matured.
    mature = (now - start) // DAY - 1
    if mature < 1:
        return False
    key = _permit()
    pipe = client.pipeline(transaction=False)
    for day in range(mature):
        for arm in ('judged', 'control'):
            prefix = f'{key}:{start}:{arm}:{day}'
            pipe.scard(prefix + ':users').get(prefix + ':saves').scard(prefix + ':changed')
    # A zero-save capture still creates all three keys. A missing set has
    # cardinality zero, so the changed set includes one non-item marker.
    raw = pipe.execute()
    counts = []
    for i in range(0, len(raw), 3):
        users, saves, changed = raw[i : i + 3]
        if not users or saves is None or not changed:
            _revoke(client, start)
            logger.warning('event=l1_trial_rollback reasons=missing_telemetry day=%d', i // 6)
            return True
        counts.extend((users, int(saves), changed - 1))
    previous: set[str] = set()
    for i in range(0, len(counts), 6):
        current = _regressions(counts[i : i + 3], counts[i + 3 : i + 6])
        confirmed = current & previous
        if confirmed:
            _revoke(client, start)
            logger.warning('event=l1_trial_rollback reasons=%s counts=%s', sorted(confirmed), counts[i - 6 : i + 6])
            return True
        previous = current
    return False


def assign(uid: str) -> Assignment | None:
    if not memory_l1_judgements_enabled() or not valid_uid(uid):
        return None
    start = None
    try:
        client = create_bounded_redis_client(0.2)
        now = int(time())
        start = _active(client, now)
        if start is None:
            return None
        judged = _judged(uid)
        if judged and _rollback(client, start, now):
            return None
        return Assignment(start, judged)
    except Exception:
        _measurement_failed(start)
        return None


def _token(uid: str, memory_id: str = '') -> str:
    return hashlib.sha256(f'{uid}/{memory_id}'.encode()).hexdigest()


# Atomic across retries and reprocessing, even across day boundaries.
_CAPTURE = """
redis.call('SADD', KEYS[1], ARGV[1])
redis.call('EXPIRE', KEYS[1], ARGV[3])
redis.call('SADD', KEYS[3], 'observed')
redis.call('EXPIRE', KEYS[3], ARGV[3])
local added = 0
for i = 4, #KEYS do
    if redis.call('SET', KEYS[i], ARGV[2], 'EX', ARGV[3], 'NX') then
        added = added + 1
    end
end
redis.call('INCRBY', KEYS[2], added)
redis.call('EXPIRE', KEYS[2], ARGV[3])
"""


def record_saves(uid: str, assignment: Assignment, memory_ids: list[str]) -> None:
    try:
        now = int(time())
        age = now - assignment.start
        if not 0 <= age < LIFETIME:
            return
        prefix = f'{_permit()}:{assignment.start}:{"judged" if assignment.judged else "control"}'
        window = f'{prefix}:{age // DAY}'
        keys = [
            window + ':users',
            window + ':saves',
            window + ':changed',
            *(f'{prefix}:item:{_token(uid, mid)}' for mid in memory_ids),
        ]
        create_bounded_redis_client(0.2).eval(_CAPTURE, len(keys), *keys, _token(uid), now, LIFETIME - age)
    except Exception:
        _measurement_failed(assignment.start)


def record_changes(uid: str, memory_ids: list[str]) -> None:
    """Count a saved item once across successful edits, deletes and batch deletes."""
    if not memory_l1_judgements_enabled():
        return
    start = None
    try:
        client = create_bounded_redis_client(0.2)
        now = int(time())
        start = _active(client, now)
        if start is None:
            return
        arm = 'judged' if _judged(uid) else 'control'
        prefix = f'{_permit()}:{start}:{arm}'
        tokens = [_token(uid, mid) for mid in memory_ids]
        saved = client.mget([f'{prefix}:item:{token}' for token in tokens])
        pipe = client.pipeline()
        for token, timestamp in zip(tokens, saved):
            if timestamp is not None and 0 <= now - int(timestamp) < DAY:
                key = f'{prefix}:{(int(timestamp) - start) // DAY}:changed'
                pipe.sadd(key, token).expire(key, LIFETIME - (now - start))
        pipe.execute()
    except Exception:
        _measurement_failed(start)
