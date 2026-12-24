"""Report deletion markers whose conversation is still there without ``deleted: true``. Read-only.

Production re-elects the purge leader every minute, so nothing here may live in one process.
One Redis record holds the position and the five-minute slot for the whole fleet. Without Redis
there is no pass: a per-process fallback would multiply the reads by the number of processes.
"""

import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from google.cloud.firestore_v1 import FieldFilter
from prometheus_client import Counter, Gauge

from database._client import get_firestore_client
from database.conversation_batch_purge_jobs import erasure_job_ref
from database.conversation_tombstones import COLLECTION
from database.firestore_retry import FIRESTORE_NO_RETRY
from database.redis_connection import create_bounded_redis_client

logger = logging.getLogger(__name__)

# One page is at most 97 markers with the lookahead, 96 parents and 96 jobs: 289 reads.
# 288 slots a day keep the fleet at 83,232, inside its 86,400 limit.
PAGE = 96
SLOT_SECONDS = 300
_CLAIM_SECONDS = 120
_POSITION_SECONDS = 48 * 3600
_MIN_AGE = timedelta(hours=1)
_REPLAY = timedelta(hours=24)
_LAG = timedelta(hours=2)
_READ: dict[str, Any] = dict(retry=FIRESTORE_NO_RETRY, timeout=2.0)

KEY = 'conversation_deletion_audit:v1'

# ARGV: token, slot seconds, claim seconds, position seconds.
_CLAIM = """
local now = tonumber(redis.call('TIME')[1])
local slot = math.floor(now / tonumber(ARGV[2]))
local row = redis.call('HMGET', KEYS[1], 'slot', 'until', 'at', 'path')
if not row[1] then
    -- New or lost record. This slot may already have had its page, so start with the next one.
    redis.call('HSET', KEYS[1], 'slot', slot)
    redis.call('EXPIRE', KEYS[1], ARGV[4])
    return {'started'}
end
if slot <= tonumber(row[1]) or now < (tonumber(row[2]) or 0) then return {'waiting'} end
-- A claim never extends the life of the saved position.
redis.call('HSET', KEYS[1], 'slot', slot, 'token', ARGV[1], 'until', now + tonumber(ARGV[3]))
return {'claimed', now, row[3] or '', row[4] or ''}
"""

# ARGV: token, position time, position path, position seconds.
_SAVE = """
local row = redis.call('HMGET', KEYS[1], 'token', 'until')
if row[1] ~= ARGV[1] or tonumber(redis.call('TIME')[1]) >= tonumber(row[2]) then return 0 end
redis.call('HSET', KEYS[1], 'at', ARGV[2], 'path', ARGV[3])
redis.call('HDEL', KEYS[1], 'token', 'until')
redis.call('EXPIRE', KEYS[1], ARGV[4])
return 1
"""

_OLDEST_UNPROCESSED = Gauge(
    'omi_conversation_deletion_audit_oldest_unprocessed_seconds',
    'Age of the oldest eligible deletion marker left after the last saved pass, zero when caught up',
)
# A former leader keeps exporting its last value. Readers must drop it by this time.
_OBSERVED_AT = Gauge(
    'omi_conversation_deletion_audit_observed_at_seconds',
    'Unix time of the pass behind the oldest unprocessed age',
)
_PASSES = Counter('omi_conversation_deletion_audit_passes_total', 'Deletion audit passes by how they ended', ['result'])
_GAPS = Counter(
    'omi_conversation_deletion_audit_gaps_total',
    'Deleted conversations found without the deleted flag, by their erasure job. A replay counts them again',
    ['erasure_job'],
)
_MERGED = Counter(
    'omi_conversation_deletion_audit_merged_total',
    'Deleted conversations without the deleted flag that were merged into another one, so they are not gaps',
)
for _erasure_job in ('missing', 'unfinished'):
    _GAPS.labels(_erasure_job)
for _result in ('saved', 'read_failed', 'position_refused', 'redis_unavailable'):
    _PASSES.labels(_result)

_redis_client: Any = None
_redis_down = False


def _run_script(client: Any, script: str, *args: Any) -> Any:
    """None means Redis did not answer, so there is no pass. Warn once per outage and process."""
    global _redis_client, _redis_down
    try:
        if client is None:
            if _redis_client is None:
                _redis_client = create_bounded_redis_client(2)
            client = _redis_client
        reply = client.eval(script, 1, KEY, *args)
    except Exception as error:
        _PASSES.labels('redis_unavailable').inc()
        if not _redis_down:
            logger.warning(
                'event=conversation_deletion_audit_skipped reason=redis_unavailable exception_type=%s',
                type(error).__name__,
            )
        _redis_down = True
        return None
    _redis_down = False
    return reply


def _text(value: Any) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


def aged_markers(since: datetime, until: datetime, *, after_path: str = '', firestore_client: Any = None) -> list:
    """One page plus a lookahead, oldest first. ``after_path`` continues inside equal timestamps."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    query = (
        client.collection_group(COLLECTION)
        .where(filter=FieldFilter('deleted_at', '>=', since))
        .where(filter=FieldFilter('deleted_at', '<', until))
        .order_by('deleted_at')
        .order_by('__name__')
    )
    if after_path:
        query = query.start_after({'deleted_at': since, '__name__': client.document(after_path)})
    return list(query.select(['deleted_at']).limit(PAGE + 1).stream(**_READ))


def _read(client: Any, refs: dict[str, Any]) -> dict[str, Any]:
    if not refs:
        return {}
    rows = {}
    for doc in client.get_all(list(refs.values()), field_paths=['deleted', 'sync_merged_into'], **_READ):
        path = doc.reference.path
        if path not in refs or path in rows or type(doc.exists) is not bool:
            raise ValueError('Unexpected audit response')
        rows[path] = doc
    if rows.keys() != refs.keys():
        raise ValueError('Incomplete audit response')
    return rows


def _check_page(client: Any, now: datetime, since: datetime, after_path: str) -> tuple[datetime, str, timedelta]:
    """Warn about unfinished deletions in one page. Return the next position and the lag left behind it."""
    until = now - _MIN_AGE
    rows = aged_markers(since, until, after_path=after_path, firestore_client=client)
    page = rows[:PAGE]
    parents, times = {}, {}
    for row in page:
        path = row.reference.path.split('/')
        if len(path) == 4 and path[0] == 'users':
            parent = client.document('users', path[1], 'conversations', path[3])
            parents[parent.path] = parent
            times[parent.path] = row.get('deleted_at')
    snapshots = _read(client, parents)
    # BatchGet is unordered. ``parents`` keeps marker order, so the first gap is the oldest.
    gaps, merged = [], 0
    for path in parents:
        state = snapshots[path].to_dict() or {}
        if not snapshots[path].exists or state.get('deleted') is True:
            continue
        if state.get('sync_merged_into'):
            merged += 1  # A redirect to the conversation that owns its audio. The delete route leaves it too.
        else:
            gaps.append(path)
    _MERGED.inc(merged)
    if gaps:
        jobs = {}
        for path in gaps:
            _, uid, _, conversation_id = path.split('/')
            job = erasure_job_ref(client, uid, conversation_id)
            jobs[job.path] = job
        # finish_run removes completed jobs. No marker stores the original cascade mode.
        unfinished = sum(job.exists for job in _read(client, jobs).values())
        missing = len(jobs) - unfinished
        _GAPS.labels('missing').inc(missing)
        _GAPS.labels('unfinished').inc(unfinished)
        logger.warning(
            'event=conversation_deletion_gap checked=%d missing_jobs=%d unfinished_jobs=%d '
            'unknown_mode=%d merged=%d oldest_age_seconds=%d',
            len(page),
            missing,
            unfinished,
            len(jobs),
            merged,
            int((now - times[gaps[0]]).total_seconds()),
        )
    if len(rows) > PAGE:
        return page[-1].get('deleted_at'), page[-1].reference.path, now - rows[PAGE].get('deleted_at')
    return until, '', timedelta()


def tick(*, firestore_client: Any = None, redis_client: Any = None) -> None:
    """Check one page if this process wins the fleet's five-minute slot. Called on every leader tick."""
    token = uuid4().hex
    claim = _run_script(redis_client, _CLAIM, token, SLOT_SECONDS, _CLAIM_SECONDS, _POSITION_SECONDS)
    if claim is None:
        return
    state = _text(claim[0])
    if state == 'started':
        logger.warning('event=conversation_deletion_audit_started replay_hours=24')
    if state != 'claimed':
        return
    now = datetime.fromtimestamp(int(claim[1]), timezone.utc)
    saved_at, after_path = _text(claim[2]), _text(claim[3])
    since = datetime.fromisoformat(saved_at) if saved_at else now - _REPLAY
    client = firestore_client if firestore_client is not None else get_firestore_client()
    try:
        position, path, lag = _check_page(client, now, since, after_path)
    except Exception:
        # The slot is spent and the position stays, so the next slot retries this page.
        _PASSES.labels('read_failed').inc()
        raise
    saved = _run_script(redis_client, _SAVE, token, position.isoformat(), path, _POSITION_SECONDS)
    if saved is None:
        return
    if not saved:
        _PASSES.labels('position_refused').inc()
        logger.warning('event=conversation_deletion_audit_position_refused')
        return
    _OLDEST_UNPROCESSED.set(lag.total_seconds())
    _OBSERVED_AT.set(time.time())
    _PASSES.labels('saved').inc()
    if lag > _LAG:
        logger.warning('event=conversation_deletion_audit_lag oldest_age_seconds=%d', int(lag.total_seconds()))
