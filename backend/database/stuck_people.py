"""Who has a stuck recording: phone refusals (Redis) and server holds (Firestore).

People are identified by ``owner_key``, the one-way sha256 the batch jobs already
carry, so both sources join and no uid is stored here. The module returns owner
keys to its one caller, which publishes counts only.

Refusals: one small hash per owner, ``file hash -> first:last:cause``. The first
refusal time survives retries, an accepted upload deletes the file, and nothing
else is stored. Holds: an ordered seek over ``(state, owner_key, ...)`` that reads
one job per owner, never the owner's backlog.
"""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Iterable
from typing import Any, NamedTuple

from google.cloud.firestore_v1 import FieldFilter

from config.batch_census import ALLOWANCE_HOLD_REASONS, COLLECTIONS
from database.redis_connection import create_bounded_redis_client

DAY = 86400
# A file nobody has retried for this long is forgotten; a phone that was off for
# a weekend keeps its original first-refusal time.
FORGET_SECONDS = 3 * DAY
# Bounds one owner's hash.
MAX_FILES_PER_OWNER = 256
_REDIS_TIMEOUT_SECONDS = 0.5
_REFUSED = 'stuck_people:refused:v1:'
_OWNERS = 'stuck_people:refused_owners:v1'
_SINCE = 'stuck_people:refused_since:v1'

# KEYS: owner hash, owner index. ARGV: now, cause, owner, forget, cap, file hashes.
_REFUSE = """
local size = redis.call('HLEN', KEYS[1])
for i = 6, #ARGV do
  local old = redis.call('HGET', KEYS[1], ARGV[i])
  if old or size < tonumber(ARGV[5]) then
    if not old then size = size + 1 end
    local first = old and string.match(old, '^(%d+):') or ARGV[1]
    redis.call('HSET', KEYS[1], ARGV[i], first .. ':' .. ARGV[1] .. ':' .. ARGV[2])
  end
end
redis.call('EXPIRE', KEYS[1], ARGV[4])
redis.call('ZADD', KEYS[2], ARGV[1], ARGV[3])
"""

# Server-held job states and the cause each one counts under. Plan holds
# (``allowance_held``) and terminal states are not stuck.
HELD_CAUSES = {
    'record_pending': 'awaiting_recording',
    'record_recovery_waiting': 'awaiting_recording',
    'ready': 'awaiting_transcription',
    'leased': 'awaiting_transcription',
    'retry': 'awaiting_transcription',
    'vendor_held': 'awaiting_transcription',
    'provider_pending': 'awaiting_transcription',
    'provider_running': 'awaiting_transcription',
    'result_ready': 'transcript_held',
    'quarantined': 'quarantined',
    'quarantine_parked': 'quarantined',
}
# These rows carry no capture time, so only the merge-pending owner index has them.
_UNCAPTURED_STATES = frozenset({'record_pending', 'record_recovery_waiting'})
_EDGES = [f'{edge:02x}' for edge in range(0, 256, 4)]
OWNER_SLICES = tuple(zip(_EDGES, [*_EDGES[1:], 'g']))
# Plan, fair-use and day-limit holds wait on the person, not on a fix.
_LIMIT_HOLDS = frozenset(
    {*ALLOWANCE_HOLD_REASONS, 'fair_use_restricted', 'daily_audio_ceiling', 'backfill_reservation'}
)
# Only before transcription does a job without a current decision keep its last hold.
_UNDECIDED_STATES = frozenset({'ready', 'leased', 'retry'})
# How far to look past one person's limit-held jobs for one that is really stuck.
MAX_LIMIT_HELD_JOBS = 50

_client: Any = None


class ReadBudgetExceeded(RuntimeError):
    """The pass would read more jobs than its budget; the caller publishes nothing."""


class ReadBudget:
    def __init__(self, limit: int):
        self.limit = limit
        self.used = 0
        self._lock = threading.Lock()

    def spend(self) -> None:
        with self._lock:
            if self.used >= self.limit:
                raise ReadBudgetExceeded()
            self.used += 1


def _redis() -> Any:
    global _client
    if _client is None:
        _client = create_bounded_redis_client(_REDIS_TIMEOUT_SECONDS)
    return _client


def owner_key(uid: str) -> str:
    return hashlib.sha256(uid.encode()).hexdigest()


def file_hashes(names: Iterable[str]) -> list[str]:
    return [hashlib.sha256(name.encode()).hexdigest()[:16] for name in names]


def record_refusal(uid: str, names: Iterable[str], cause: str, now: float) -> None:
    owner = owner_key(uid)
    _redis().eval(
        _REFUSE,
        2,
        _REFUSED + owner,
        _OWNERS,
        int(now),
        cause,
        owner,
        FORGET_SECONDS,
        MAX_FILES_PER_OWNER,
        *file_hashes(names),
    )


def record_acceptance(uid: str, names: Iterable[str]) -> None:
    _redis().hdel(_REFUSED + owner_key(uid), *file_hashes(names))


def _text(value: Any) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


def refused_since(now: float) -> float:
    """When this store began recording; younger than a day, it cannot show a day-old refusal."""
    client = _redis()
    client.set(_SINCE, int(now), nx=True)
    return float(_text(client.get(_SINCE)))


class Refusals(NamedTuple):
    oldest: dict[str, tuple[float, str]]
    any_24h_168h: int


def refused_people(now: float) -> Refusals:
    """Keep each owner's oldest active refusal and count owners with any file in the age window."""
    client = _redis()
    client.zremrangebyscore(_OWNERS, '-inf', int(now - FORGET_SECONDS))
    owners = [_text(owner) for owner in client.zrangebyscore(_OWNERS, int(now - DAY), '+inf')]
    people: dict[str, tuple[float, str]] = {}
    any_24h_168h = 0
    for start in range(0, len(owners), 50):
        page = owners[start : start + 50]
        pipe = client.pipeline(transaction=False)
        for owner in page:
            pipe.hgetall(_REFUSED + owner)
        for owner, files in zip(page, pipe.execute(), strict=True):
            forgotten = []
            in_window = False
            for name, value in files.items():
                first, last, cause = _text(value).split(':', 2)
                last_at = float(last)
                if last_at < now - FORGET_SECONDS:
                    forgotten.append(name)
                elif last_at >= now - DAY:
                    first_at = float(first)
                    if last_at <= now and DAY <= now - first_at < 7 * DAY:
                        in_window = True
                    if owner not in people or first_at < people[owner][0]:
                        people[owner] = (first_at, cause)
            if in_window:
                any_24h_168h += 1
            if forgotten:
                client.hdel(_REFUSED + owner, *forgotten)
    return Refusals(people, any_24h_168h)


def next_held_job(
    client: Any, state: str, after: str, before: str, *, seen: dict[str, Any] | None = None
) -> dict[str, Any] | None:
    """The next job by owner, then capture time: past owner ``after``, or past the job ``seen``."""
    query = client.collection(COLLECTIONS['jobs'][0]).where(filter=FieldFilter('state', '==', state))
    captured = state not in _UNCAPTURED_STATES
    if not captured:
        query = query.where(filter=FieldFilter('merge_pending', '==', False))
    query = (
        query.where(filter=FieldFilter('owner_key', '>', after))
        .where(filter=FieldFilter('owner_key', '<', before))
        .order_by('owner_key')
    )
    if captured:
        query = query.order_by('capture_at').order_by('segment_id')
    if seen is not None:
        query = query.start_after({field: seen[field] for field in ('owner_key', 'capture_at', 'segment_id')})
    query = query.select(
        [
            'owner_key',
            'owner_id',
            'capture_at',
            'segment_id',
            'enqueued_at',
            'compute_decision.outcome',
            'compute_decision.reason',
            'last_policy_hold.reason',
        ]
    )
    docs = list(query.limit(1).stream(timeout=30))
    return docs[0].to_dict() if docs else None


def oldest_owner_job(client: Any, state: str, owner_id: str) -> dict[str, Any] | None:
    """The owner's first-accepted job in ``state``. Only for small stocks: it merges two indexes."""
    query = (
        client.collection(COLLECTIONS['jobs'][0])
        .where(filter=FieldFilter('state', '==', state))
        .where(filter=FieldFilter('owner_id', '==', owner_id))
        .order_by('enqueued_at')
        .select(['enqueued_at'])
    )
    docs = list(query.limit(1).stream(timeout=30))
    return docs[0].to_dict() if docs else None


def _limit_held(state: str, job: dict[str, Any]) -> bool:
    decision = job.get('compute_decision') or {}
    if decision:
        return decision.get('outcome') == 'held' and decision.get('reason') in _LIMIT_HOLDS
    return state in _UNDECIDED_STATES and (job.get('last_policy_hold') or {}).get('reason') in _LIMIT_HOLDS


def held_people(client: Any, state: str, owners: tuple[str, str], budget: ReadBudget) -> dict[str, float]:
    """Owner -> server acceptance time of that owner's job in ``state``, for one owner-key slice."""
    after, before = owners
    people: dict[str, float] = {}
    seen: dict[str, Any] | None = None
    skipped = 0
    while True:
        budget.spend()
        job = next_held_job(client, state, after, before, seen=seen)
        if job is None:
            return people
        owner = job['owner_key']
        if _limit_held(state, job):
            skipped = skipped + 1 if seen is not None and seen['owner_key'] == owner else 1
            # Uncaptured rows have no capture time to page from, so their owner is passed over.
            if skipped < MAX_LIMIT_HELD_JOBS and state not in _UNCAPTURED_STATES:
                seen = job
                continue
        else:
            if state in _UNCAPTURED_STATES and job.get('owner_id'):
                # The owner index has no clock here, so ask for this owner's oldest.
                budget.spend()
                job = oldest_owner_job(client, state, job['owner_id']) or job
            accepted_at = job.get('enqueued_at')
            if isinstance(accepted_at, (int, float)) and accepted_at > 0:
                people[owner] = float(accepted_at)
        after, seen = owner, None
