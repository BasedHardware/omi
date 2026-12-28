"""One pause per account while the person's own provider key is refused.

Without it every waiting upload runs its notes, is refused and comes back for another run. The transcripts are
shown without notes meanwhile; this record only says why, for which keys, and when one upload may try again.
Without Redis there is no pause, and the upload runs on the person's keys.
"""

import json
import logging
import math
import time
from typing import Any, NamedTuple, Optional

from database import redis_db
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

FIRST_PAUSE_SECONDS = 60
LONGEST_PAUSE_SECONDS = 60 * 60
# Longer than any single run, so a slow probe is never joined by a second one.
PROBE_SECONDS = 5 * 60
RECORD_SECONDS = 7 * 24 * 60 * 60


class Wait(NamedTuple):
    code: str
    seconds: int


class Admission(NamedTuple):
    refusals: int  # In a row, as this run found them.
    wait: Optional[Wait] = None


def _record_key(uid: str) -> str:
    return f'own_key_pause:v1:{uid}'


def _probe_key(uid: str) -> str:
    return f'own_key_probe:v1:{uid}'


def _read(uid: str, keys: str) -> Optional[dict[str, Any]]:
    raw = redis_db.r.get(_record_key(uid))
    record = json.loads(raw) if raw else None
    return record if record and record['keys'] == keys else None


def _forget(uid: str) -> None:
    redis_db.r.delete(_record_key(uid), _probe_key(uid))


def _without_redis(error: Exception) -> None:
    logger.warning('own_key_pause_unavailable error=%s', type(error).__name__)
    record_fallback(component='other', from_mode='own_key_pause', to_mode='run', reason='other', outcome='degraded')


def admit(uid: str, keys: str) -> Admission:
    """Let this run go, or say how long it waits. ``keys`` identifies the keys the request carries."""
    try:
        record = _read(uid, keys)
        if record is None:
            return Admission(0)
        seconds = math.ceil(record['retry_at'] - time.time())
        if seconds <= 0:
            if redis_db.r.set(_probe_key(uid), '1', ex=PROBE_SECONDS, nx=True):
                return Admission(record['refusals'])
            seconds = FIRST_PAUSE_SECONDS
        return Admission(record['refusals'], Wait(record['code'], seconds))
    except Exception as error:
        _without_redis(error)
        return Admission(0)


def refuse(uid: str, keys: str, code: str, admission: Admission) -> int:
    """Record a refused run and return the seconds until the next one."""
    try:
        record = _read(uid, keys)
        refusals = record['refusals'] if record else 0
        if record and refusals > admission.refusals:
            # This run started before the refusal on record, so it is no second attempt.
            return max(1, math.ceil(record['retry_at'] - time.time()))
        pause = min(FIRST_PAUSE_SECONDS * 2 ** min(refusals, 10), LONGEST_PAUSE_SECONDS)
        record = {'code': code, 'keys': keys, 'refusals': refusals + 1, 'retry_at': time.time() + pause}
        redis_db.r.set(_record_key(uid), json.dumps(record), ex=RECORD_SECONDS)
        redis_db.r.delete(_probe_key(uid))
        return pause
    except Exception as error:
        _without_redis(error)
        return FIRST_PAUSE_SECONDS


def accept(uid: str, keys: str, admission: Admission) -> None:
    """The keys worked. A run from before the last refusal does not prove that they work now."""
    try:
        record = _read(uid, keys)
        if record and record['refusals'] <= admission.refusals:
            _forget(uid)
    except Exception as error:
        _without_redis(error)
