"""
Redis-backed sync job storage for v2 async sync-local-files.

Jobs are ephemeral — they exist only long enough for the app to reconcile
results. Redis is the right store: no Firestore costs, automatic TTL cleanup.

Key format: sync_job:{job_id}
TTL: 24 hours (refreshed on each update), with opt-in shorter retention for
successful results and metric-only deduplication. See the runtime getters.

The TTL governs how long a finished job's result stays queryable. The client
uploads audio, marks the recording "uploaded", and reconciles it against this
job_id later. A 24h window covers the common "open the app about once a day"
pattern, so the app can learn a job already succeeded and just fetch the
conversation ids instead of re-uploading and re-transcribing the audio.

This is an efficiency window, NOT a correctness mechanism: the client keeps
the local audio file until the job is confirmed synced, so an expired/unknown
job always falls back to a safe re-upload (server dedups by segment timestamp).

Do NOT conflate with STALE_THRESHOLD_SECONDS below — that is a separate
in-flight processing-liveness guard and must stay short.
"""

import json
import logging
import os
import time
import uuid
from config.reliability_experiments import enabled as experiment
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, Optional, Set, cast

from config.home_processing import ownership_enabled
from config.sync_telemetry import bounded_correlation_ref, bounded_exception_class, bounded_sync_phase
from database import sync_dead_letters
from database.redis_db import r
from utils.observability.fallback import record_fallback
from utils.sync import stage as sync_stage
from utils.sync.assignment_errors import bounded_sync_assignment_subtype

logger = logging.getLogger(__name__)

JOB_KEY_PREFIX = 'sync_job:'
JOB_TTL_SECONDS = 86400  # 24 hours — reconcile window (see module docstring)
COMPLETED_TTL_ENV = 'SYNC_JOB_COMPLETED_TTL_SECONDS'
METRIC_ONCE_TTL_ENV = 'SYNC_JOB_METRIC_ONCE_TTL_SECONDS'
STALE_THRESHOLD_SECONDS = 600  # 10 minutes — if processing exceeds this, treat as failed
# Cloud Tasks dispatch is near-immediate and its named task is created before
# the 202 returns. A cloud_tasks job still 'queued' this long has lost its task
# (enqueue_uncertain, queue purge) and would otherwise sit until JOB_TTL expiry
# with the client polling the whole time (#10033). Generous enough to absorb a
# transient worker outage riding Cloud Tasks retry backoff.
QUEUED_DISPATCH_STALE_SECONDS = 1800  # 30 minutes

TERMINAL_STATUSES = ('completed', 'partial_failure', 'failed')
_SYNC_JOB_OUTCOMES = (
    'success',
    'expected_silence',
    'empty_unexpected',
    'timeout',
    'upstream_error',
    'config_error',
    'invalid_input',
    'superseded',
)
_SYNC_LANES = ('fresh', 'backfill')
_SYNC_PROVIDERS = ('deepgram', 'modulate', 'parakeet')
_SYNC_MODELS = ('nova-3', 'velma-2', 'parakeet')
_SYNC_DISPATCH_MODES = ('inline', 'cloud_tasks', 'sequenced')
SYNC_LEDGER_FENCE_MODE_ENV = 'SYNC_LEDGER_FENCE_MODE'

RUN_LOCK_KEY_PREFIX = 'sync_job_lock:'
RUN_LOCK_EPOCH_KEY_PREFIX = 'sync_job_lock_epoch:'
# Must stay above the handler's request timeout (HTTP_SYNC_JOBS_RUN_TIMEOUT,
# 1500s) so the lock can never expire while a run is still executing.
RUN_LOCK_TTL_SECONDS = 1800
# Renew well before both the ten-minute stale detector and lease expiry. The
# heartbeat protects normal inline execution; inline jobs are separately
# excluded from stale-poll terminalization because a lease alone cannot fence a
# threadpool leaf that outlives coordinator cancellation.
RUN_LOCK_HEARTBEAT_SECONDS = 300
# Stop an inline coordinator while its last known-good lease still has this
# much lifetime. A Redis renewal that is unavailable or hung must never let
# un-fenced work continue beyond the token's TTL.
RUN_LOCK_RENEWAL_SAFETY_SECONDS = RUN_LOCK_HEARTBEAT_SECONDS

PROCESSED_SEGMENTS_KEY_PREFIX = 'sync_job_segments:'
ONCE_KEY_PREFIX = 'sync_job_once:'


def _key(key: str) -> str:
    """Keep prod's existing job and run-lease keys; isolate shared Redis in dev."""
    return sync_stage.redis_key(key)


def _retention_seconds(env_name: str) -> int:
    """Land dark; bad or out-of-range config preserves today's 24h retention.

    Only allow reductions with a minimum one-hour recovery/observability
    window. Read at the write boundary so tests and runtime configuration do
    not depend on import order. Never print the environment value.
    """
    try:
        seconds = int(os.getenv(env_name, str(JOB_TTL_SECONDS)))
    except ValueError:
        seconds = JOB_TTL_SECONDS
    return seconds if 3600 <= seconds <= JOB_TTL_SECONDS else JOB_TTL_SECONDS


def _job_retention_seconds(job: Dict[str, Any]) -> int:
    # Failed/partial results still own retry/dead-letter recovery material;
    # queued/processing jobs must survive dispatch delays and retries.
    if job.get('status') == 'completed':
        return _retention_seconds(COMPLETED_TTL_ENV)
    return JOB_TTL_SECONDS


class FencedSyncJobMutationOutcome(str, Enum):
    """Result of a run-token-fenced Redis job mutation."""

    APPLIED = 'applied'
    CONFLICT = 'conflict'
    MISSING_OWNER = 'missing_owner'
    STALE_OWNER = 'stale_owner'
    MISSING_JOB = 'missing_job'
    INVALID_JOB = 'invalid_job'
    INVALID_STATE = 'invalid_state'


class SyncLedgerFenceMode(str, Enum):
    """Rollout mode for the epoch-aware sync ledger protocol.

    ``legacy`` deliberately uses the pre-fence worker protocol while mixed
    revisions can still exist. ``standby`` is the hard cutover barrier: no
    sync admission or task work may start. ``active`` is safe only after the
    cutover workflow has retired all old revisions.
    """

    LEGACY = 'legacy'
    STANDBY = 'standby'
    ACTIVE = 'active'


def get_sync_ledger_fence_mode() -> SyncLedgerFenceMode:
    """Return the bounded rollout mode, failing closed on invalid config."""
    raw = os.getenv(SYNC_LEDGER_FENCE_MODE_ENV, SyncLedgerFenceMode.LEGACY.value).strip().lower()
    try:
        return SyncLedgerFenceMode(raw)
    except ValueError:
        # A bad rollout setting must preserve on-device audio and queued work,
        # not accidentally run a half-enabled epoch protocol.
        logger.error('event=sync_ledger_fence_mode outcome=invalid_config')
        return SyncLedgerFenceMode.STANDBY


def sync_ledger_fence_standby_configured() -> bool:
    """Whether standby is the configured mode, not an invalid setting failing closed to it."""
    raw = os.getenv(SYNC_LEDGER_FENCE_MODE_ENV, SyncLedgerFenceMode.LEGACY.value).strip().lower()
    return raw == SyncLedgerFenceMode.STANDBY.value


def sync_job_uses_ledger_fence(job: Dict[str, Any]) -> bool:
    """Whether this persisted job was admitted after the active cutover."""
    return job.get('ledger_fence_mode') == SyncLedgerFenceMode.ACTIVE.value


@dataclass(frozen=True)
class FencedSyncJobMutation:
    """The result of changing a job while holding its current run token.

    Callers must treat every non-``APPLIED`` result as no ownership proof: no
    terminal side effects, claim release, cleanup, or retry-material deletion
    may follow it.
    """

    outcome: FencedSyncJobMutationOutcome
    job: Optional[Dict[str, Any]] = None
    raw_job: Optional[str] = field(default=None, repr=False, compare=False)

    @property
    def applied(self) -> bool:
        return self.outcome is FencedSyncJobMutationOutcome.APPLIED


def create_sync_job(
    uid: str,
    total_files: int,
    total_segments: int,
    job_id: Optional[str] = None,
    *,
    lane: str = 'fresh',
    capture_time_trust: str = 'legacy',
    recording_age_seconds: Optional[int] = None,
    content_id: Optional[str] = None,
    dispatch_mode: str = 'inline',
    ledger_fence_mode: str = SyncLedgerFenceMode.LEGACY.value,
    recording_ids: list[str] | None = None,
    target_conversation_id: str | None = None,
    end_id: str | None = None,
    end_through_s: float | None = None,
    policy=None,
) -> Dict[str, Any]:
    """Create a new sync job and store in Redis. Returns the job dict."""
    if job_id is None:
        job_id = str(uuid.uuid4())
    from config.policy import resolve_batch_policy

    policy = policy or resolve_batch_policy(uid)
    now = time.time()
    job: Dict[str, Any] = {
        'job_id': job_id,
        'created_stage': sync_stage.current_stage(),
        'uid': uid,
        'status': 'queued',
        'created_at': now,
        'started_at': None,
        'updated_at': now,
        'completed_at': None,
        'total_files': total_files,
        'total_segments': total_segments,
        'processed_segments': 0,
        'successful_segments': 0,
        'failed_segments': 0,
        'result': None,
        'recording_ids': sorted(set(recording_ids or [])),
        'target_conversation_id': target_conversation_id,
        'error': None,
        'reason_code': None,
        'retry_after': None,
        'lane': lane,
        'capture_time_trust': capture_time_trust,
        'recording_age_seconds': recording_age_seconds,
        'content_id': content_id,
        'dispatch_mode': dispatch_mode if dispatch_mode in _SYNC_DISPATCH_MODES else 'inline',
        # Persist the protocol choice per job. This prevents an active
        # revision from fencing a job started before the hard old-revision
        # retirement, and prevents a later configuration regression from
        # silently downgrading a fenced job to legacy behavior.
        'policy': policy.to_dict(),
        'policy_source': 'admission',
        'ledger_fence_mode': (
            SyncLedgerFenceMode.ACTIVE.value
            if ledger_fence_mode == SyncLedgerFenceMode.ACTIVE.value
            else SyncLedgerFenceMode.LEGACY.value
        ),
    }
    if end_id:
        job.update(end_id=end_id, end_through_s=end_through_s)
    key = _key(f'{JOB_KEY_PREFIX}{job_id}')
    r.set(key, json.dumps(job, default=str), ex=JOB_TTL_SECONDS)
    index_key = _key(f'pending_sync_jobs:{uid}')
    try:
        r.zadd(index_key, {job_id: now})
        r.zremrangebyrank(index_key, 0, -101)
        r.expire(index_key, JOB_TTL_SECONDS)
    except Exception:
        record_fallback(
            component='sync_dispatch', from_mode='redis', to_mode='none', reason='other', outcome='degraded'
        )
    return job


def delete_sync_job(job_id: str) -> None:
    r.delete(_key(f'{JOB_KEY_PREFIX}{job_id}'))


def get_sync_job(job_id: str) -> Optional[Dict[str, Any]]:
    """Read a sync job without acquiring terminal-write authority.

    An old progress timestamp is not proof that the run lease has expired.
    The authenticated status route owns stale Cloud Tasks recovery: acquire
    the run lease, re-read, then use the fenced finalizer. Inline work owns
    its own terminal transition, including executor leaves still in flight.
    """
    data = r.get(_key(f'{JOB_KEY_PREFIX}{job_id}'))
    if not data:
        return None
    try:
        raw = json.loads(_as_redis_text(data))
    except (TypeError, ValueError, json.JSONDecodeError):
        # A corrupt or legacy blob must not 500 the status poll. redis_db is fail-open and the
        # fenced mutation paths below already guard the identical json.loads; an unparseable job
        # is treated as an unknown job.
        return None
    return cast(Dict[str, Any], raw) if isinstance(raw, dict) else None


def load_sync_job_policy(job_id: str, *, policy=None) -> Optional[Dict[str, Any]]:
    """Admission-only policy repair; status, worker and projection reads stay pure.

    An admitting caller may supply an already recorded admission part or
    resolve once here. Non-admission roles do not call this mutating helper.
    """
    data = r.get(_key(f'{JOB_KEY_PREFIX}{job_id}'))
    if not data:
        return None
    try:
        raw = json.loads(_as_redis_text(data))
    except (TypeError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    if isinstance(raw.get('policy'), dict) or not isinstance(raw.get('uid'), str):
        return raw
    return _pin_legacy_job_policy(job_id, raw, _as_redis_text(data), policy=policy)


def _pin_legacy_job_policy(job_id: str, job: Dict[str, Any], raw: str, *, policy=None) -> Optional[Dict[str, Any]]:
    """CAS an old job's first policy without losing progress or resetting TTL."""
    from config.policy import resolve_batch_policy
    from config.policy.telemetry import record_policy_source

    policy = policy or resolve_batch_policy(job['uid'], source='fallback')
    original_uid = job['uid']
    script = (
        "if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end "
        "redis.call('SET', KEYS[1], ARGV[2], 'KEEPTTL') return 1"
    )
    key = _key(f'{JOB_KEY_PREFIX}{job_id}')
    for _ in range(3):
        updated = {**job, 'policy': policy.to_dict(), 'policy_source': 'fallback'}
        if r.eval(script, 1, key, raw, json.dumps(updated, default=str)) == 1:
            record_policy_source('fallback', policy.policy_id)
            return updated
        current = r.get(key)
        if not current:
            return None
        try:
            raw = _as_redis_text(current)
            decoded = json.loads(raw)
        except (TypeError, ValueError):
            return None
        if not isinstance(decoded, dict) or decoded.get('uid') != original_uid:
            return None
        job = decoded
        if isinstance(job.get('policy'), dict):
            return job  # A concurrent reader's persisted snapshot wins.
    raise RuntimeError('sync job policy persistence contended')  # Never expose an unrecorded policy.


def _sequenced_stale_seconds() -> int:
    try:
        seconds = int(os.getenv('SYNC_SEQUENCED_STALE_SECONDS', '43200'))
    except (ValueError, TypeError):
        seconds = 43200
    return seconds if seconds > 0 else 43200


def is_sync_job_stale(job: Dict[str, Any], *, now: Optional[float] = None) -> bool:
    """Return whether a 'processing' job has gone silent past the stale bound.

    A read must never publish a terminal failure: callers first acquire the
    per-job run lease, re-read, then finalize/release retry material.

    Queued inline jobs are never stale — their coordinator is the request
    itself, and a saturated pool must not fail them (#7469). A queued
    cloud_tasks job is different: its named task is the only thing that will
    ever start it, and a lost task (enqueue_uncertain, queue purge) leaves the
    job 'queued' until JOB_TTL expiry with the client polling the whole time
    (#10033) — so it goes stale after QUEUED_DISPATCH_STALE_SECONDS. Only a
    job no attempt ever started qualifies: a worker re-queuing between Cloud
    Tasks retries (mark_job_queued_for_retry) sets ``attempt``/``started_at``,
    and that pending retry must never be flipped terminal by a poll, however
    long its backoff — unless an overdue ``deferred_until`` marker proves the
    budget-deferral chain already consumed the whole attempt contract, in
    which case no queue retry is coming and the marker's horizon is the
    recovery bound.
    """
    status = job.get('status')
    dispatch_mode = job.get('dispatch_mode')
    reference_time = time.time() if now is None else now

    # Marker read before any status branching: a budget expiry can land during
    # staged-file download or other post-lock work before the attempt marks the
    # job processing, and the delayed replacement is scheduled past the
    # preserved run lock's TTL — beyond the queued dispatch-stale threshold.
    # Whether the deferral caught the job queued or processing, the silence
    # until the replacement is due is planned, not a lost dispatch: a poll in
    # the unlocked gap must not finalize it in either state.
    raw_deferred_until = job.get('deferred_until')
    deferred_until = (
        float(raw_deferred_until)
        if isinstance(raw_deferred_until, (int, float)) and not isinstance(raw_deferred_until, bool)
        else None
    )
    deferred = deferred_until is not None

    if (
        status == 'queued'
        and not (dispatch_mode == 'cloud_tasks' and deferred)
        and (job.get('started_at') is not None or job.get('attempt') is not None)
    ):
        return False

    if dispatch_mode == 'sequenced' and status in ('queued', 'processing'):
        # The UID owner/sweeper owns liveness for accepted sequenced jobs.
        # Waiting in the per-UID queue can take several hours on heavy accounts.
        # However, an unstarted queued or lost processing sequenced job exceeding
        # the 12h wait limit must not deadlock the account queue forever (#21943).
        threshold = _sequenced_stale_seconds()
    elif status == 'processing':
        if deferred and reference_time < deferred_until:
            return False
        threshold = STALE_THRESHOLD_SECONDS
    elif status == 'queued' and dispatch_mode == 'cloud_tasks' and deferred and reference_time < deferred_until:
        # The replacement is deliberately scheduled ~31 minutes out (past the
        # preserved lock's TTL); the 30-minute queued-dispatch-stale threshold
        # would classify it dispatch-lost before it is due. Guard the window
        # exactly as the processing branch does, then resume normal
        # queued-dispatch staleness once the replacement is overdue.
        return False
    elif status == 'queued' and dispatch_mode == 'cloud_tasks' and deferred:
        # Overdue deferred marker: the final replacement either exhausted the
        # attempt contract (deferrals_exhausted) or was never scheduled, and no
        # sequencer owner or run lock remains to resume the job. A prior
        # retryable failure (mark_job_queued_for_retry) leaves attempt/started_at
        # populated, but that pending queue retry can never run — the queue's
        # attempts were already spent earning those deferrals — so the
        # never-stale pending-retry exemption must not strand the job and its
        # content claim until the Redis TTL. The overdue marker itself is the
        # recovery signal: make the queued state stale on the processing
        # threshold, the same bound the marker-horizon comment above promises.
        threshold = STALE_THRESHOLD_SECONDS
    elif status == 'queued' and dispatch_mode == 'cloud_tasks':
        threshold = QUEUED_DISPATCH_STALE_SECONDS
    else:
        return False
    updated_at = job.get('updated_at') or job.get('created_at')
    if not isinstance(updated_at, (int, float)):
        return False
    return reference_time - updated_at > threshold


def _as_redis_text(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode('utf-8')
    return str(value)


def sync_job_key_exists(job_id: str) -> bool:
    """Raw existence proof: corrupt JSON is present; Redis failures propagate."""
    return bool(r.exists(_key(f'{JOB_KEY_PREFIX}{job_id}')))


def sync_job_run_lock_present(job_id: str) -> bool:
    """Conservatively refuse a replacement dispatch while a worker still owns its run lock."""
    return bool(r.exists(_key(f'{RUN_LOCK_KEY_PREFIX}{job_id}')))


def _backfill_dead_letter_pending(job_id: str, job: Optional[Dict[str, Any]], reason_code: Any) -> None:
    """Write the durable pending record before a backfill terminal Redis publish.

    A Firestore failure must propagate: terminalizing Redis without the
    durable record is worse than retrying the publish.
    """
    if not isinstance(job, dict) or job.get('lane') != 'backfill':
        return
    sync_dead_letters.record_dead_letter_pending(
        job_id=job_id,
        uid=job.get('uid'),
        conversation_id=job.get('conversation_id'),
        failure_code=sync_dead_letters.dead_letter_failure_code(reason_code),
    )


def _backfill_dead_letter_confirmed(job_id: str, job: Optional[Dict[str, Any]]) -> None:
    """Confirm the pending record after a winning backfill terminal CAS."""
    if not isinstance(job, dict) or job.get('lane') != 'backfill':
        return
    sync_dead_letters.confirm_dead_letter(job_id)


# Match SyncLocalFilesResultResponse's wire fields. The two internal strike
# fields must survive terminal polling/task cleanup races; they are not wire
# fields but prevent repeated persistence failures from retrying indefinitely.
_TERMINAL_RESULT_FIELDS = frozenset(
    (
        'new_memories',
        'updated_memories',
        'failed_segments',
        'total_segments',
        'errors',
        'repeat_failure_key',
        'repeat_failure_fingerprint',
        'frame_outcomes_v1',
    )
)


def _compact_terminal_job(job: Dict[str, Any]) -> None:
    """Discard retry-only state after a terminal transition, preserving poll JSON.

    Keep ownership/content/dispatch/fence metadata: terminal readers still use
    it to retire durable claims and release per-user slots. Telemetry uses the
    original result passed to the finalizer, not this stored projection.
    """
    if job.get('status') not in TERMINAL_STATUSES:
        return
    job.pop('partial_result', None)
    job.pop('last_error', None)
    result = job.get('result')
    if isinstance(result, dict):
        compact = {key: value for key, value in result.items() if key in _TERMINAL_RESULT_FIELDS}
        # The route includes result only when truthy. Preserve that distinction
        # even for a legacy telemetry-only result whose typed response is defaults.
        job['result'] = compact if compact or not result else {'new_memories': []}


def receipt_channel(uid: str) -> str:
    return _key(f'sync_receipt_ready:{uid}')


RECEIPT_NOTE_TTL_SECONDS = 3600


def receipt_note_key(uid: str, job_id: str) -> str:
    return _key(f'sync_receipt_done:{uid}:{job_id}')


def leave_receipt_note(uid: str, job_id: str) -> None:
    """Record that this job finished, before its wake is published.

    A waiter that subscribes after the wake finds the note; one that subscribed before gets the wake.
    Callers must already have admitted this account under receipt_long_poll before writing any note or wake.
    """
    r.set(receipt_note_key(uid, job_id), '1', ex=RECEIPT_NOTE_TTL_SECONDS)


def _cleanup_terminal_segments(job_id: str, job: Optional[Dict[str, Any]]) -> None:
    """Only a winning terminal CAS authorizes removal of retry checkpoints."""
    if job is None or job.get('status') not in TERMINAL_STATUSES:
        return
    if experiment('receipt_long_poll', job.get('uid')):
        try:
            leave_receipt_note(job['uid'], job_id)
            r.publish(receipt_channel(job['uid']), job_id)
        except Exception as error:
            # The terminal CAS is authoritative. The phone's paced poll recovers a missed wake.
            logger.warning('sync receipt wake unavailable exception_type=%s', type(error).__name__)
    try:
        r.delete(_key(f'{PROCESSED_SEGMENTS_KEY_PREFIX}{job_id}'))
    except Exception as error:
        # A cleanup outage must not turn a committed success into a retry or
        # prevent durable claim cleanup. The existing set retains its TTL.
        logger.warning('sync terminal segment cleanup failed exception_type=%s', type(error).__name__)
        record_fallback(
            component='sync_dispatch',
            from_mode='terminal_segment_cleanup',
            to_mode='ttl_cleanup',
            reason='other',
            outcome='degraded',
            log=logger,
        )


_LEGACY_JOB_MUTATION_MAX_RETRIES = 3

# This intentionally compares opaque JSON rather than parsing it in Lua. The
# job payload includes nested results where Redis Lua cjson can change empty
# array/object shapes. A raw CAS lets Python re-read and re-evaluate the
# terminal-state guard on every conflicting writer instead.
_LEGACY_JOB_MUTATION_SCRIPT = """
local raw_job = redis.call('get', KEYS[1])
if raw_job == false then
    return {'missing_job'}
end
if raw_job ~= ARGV[1] then
    return {'conflict', raw_job}
end
redis.call('set', KEYS[1], ARGV[2], 'EX', ARGV[3])
return {'applied', ARGV[2]}
"""


def _decode_legacy_job_mutation(response: Any) -> FencedSyncJobMutation:
    """Decode a raw-CAS response used by the pre-fence compatibility path."""
    if not isinstance(response, (list, tuple)) or not response:
        raise RuntimeError('sync job legacy mutation returned an invalid Redis response')

    try:
        outcome = FencedSyncJobMutationOutcome(_as_redis_text(response[0]))
    except ValueError as error:
        raise RuntimeError('sync job legacy mutation returned an unknown Redis outcome') from error
    if outcome not in (FencedSyncJobMutationOutcome.APPLIED, FencedSyncJobMutationOutcome.CONFLICT):
        return FencedSyncJobMutation(outcome)
    if len(response) < 2:
        return FencedSyncJobMutation(FencedSyncJobMutationOutcome.INVALID_JOB)
    try:
        raw_text = _as_redis_text(response[1])
        raw_job = json.loads(raw_text)
    except (TypeError, ValueError, json.JSONDecodeError):
        return FencedSyncJobMutation(FencedSyncJobMutationOutcome.INVALID_JOB)
    if not isinstance(raw_job, dict):
        return FencedSyncJobMutation(FencedSyncJobMutationOutcome.INVALID_JOB)
    return FencedSyncJobMutation(outcome, cast(Dict[str, Any], raw_job), raw_text)


def update_sync_job(job_id: str, updates: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Atomically update a legacy job without resurrecting a terminal state.

    Mixed revisions cannot share the epoch-aware protocol: an old binary can
    only understand the historical tokenless job document. New binaries still
    make those writes monotone with a raw JSON compare-and-set. If a competing
    worker terminalizes first, this path returns ``None`` rather than changing
    a truthful ``failed``/``partial_failure`` result back to ``completed`` or
    ``queued``. The later protected cutover retires blind old-binary writes
    before epoch fencing is enabled.
    """
    key = _key(f'{JOB_KEY_PREFIX}{job_id}')
    data = r.get(key)
    if not data:
        return None
    current_raw = _as_redis_text(data)
    try:
        decoded = json.loads(current_raw)
    except (TypeError, ValueError, json.JSONDecodeError):
        # Corrupt/legacy blob: treat as an unresolvable job and skip the mutation, matching the
        # isinstance(dict) guard just below and the fenced paths' json.loads handling.
        return None
    if not isinstance(decoded, dict):
        return None
    current_job = cast(Dict[str, Any], decoded)
    payload = dict(updates)
    payload['updated_at'] = time.time()

    for _ in range(_LEGACY_JOB_MUTATION_MAX_RETRIES):
        # This guard runs immediately before the exact JSON CAS. If another
        # writer wins first, the conflict response becomes the new input and
        # is checked again—two stale readers cannot bypass it.
        if current_job.get('status') in TERMINAL_STATUSES:
            return None
        next_job = dict(current_job)
        next_job.update(payload)
        _compact_terminal_job(next_job)
        next_raw = json.dumps(next_job, default=str, separators=(',', ':'))
        mutation = _decode_legacy_job_mutation(
            r.eval(
                _LEGACY_JOB_MUTATION_SCRIPT,
                1,
                key,
                current_raw,
                next_raw,
                _job_retention_seconds(next_job),
            )
        )
        if mutation.outcome is FencedSyncJobMutationOutcome.APPLIED:
            _cleanup_terminal_segments(job_id, mutation.job)
            return mutation.job
        if mutation.outcome is not FencedSyncJobMutationOutcome.CONFLICT:
            return None
        if mutation.raw_job is None or mutation.job is None:
            return None
        current_raw = mutation.raw_job
        current_job = mutation.job
    return None


_FENCED_JOB_MUTATION_MAX_RETRIES = 3

_FENCED_JOB_MUTATION_SCRIPT = """
local owner = redis.call('get', KEYS[1])
if owner == false then
    return {'missing_owner'}
end
if owner ~= ARGV[1] then
    return {'stale_owner'}
end

local raw_job = redis.call('get', KEYS[2])
if raw_job == false then
    return {'missing_job'}
end
if raw_job ~= ARGV[2] then
    return {'conflict', raw_job}
end
redis.call('set', KEYS[2], ARGV[3], 'EX', ARGV[4])
return {'applied', ARGV[3]}
"""


def _decode_fenced_mutation(response: Any) -> FencedSyncJobMutation:
    if not isinstance(response, (list, tuple)) or not response:
        raise RuntimeError('sync job fenced mutation returned an invalid Redis response')

    try:
        outcome = FencedSyncJobMutationOutcome(_as_redis_text(response[0]))
    except ValueError as error:
        raise RuntimeError('sync job fenced mutation returned an unknown Redis outcome') from error

    if outcome not in (FencedSyncJobMutationOutcome.APPLIED, FencedSyncJobMutationOutcome.CONFLICT):
        return FencedSyncJobMutation(outcome)
    if len(response) < 2:
        return FencedSyncJobMutation(FencedSyncJobMutationOutcome.INVALID_JOB)

    try:
        raw_text = _as_redis_text(response[1])
        raw_job = json.loads(raw_text)
    except (TypeError, ValueError, json.JSONDecodeError):
        return FencedSyncJobMutation(FencedSyncJobMutationOutcome.INVALID_JOB)
    if not isinstance(raw_job, dict):
        return FencedSyncJobMutation(FencedSyncJobMutationOutcome.INVALID_JOB)
    return FencedSyncJobMutation(outcome, cast(Dict[str, Any], raw_job), raw_text)


def _decode_fence_only_mutation(response: Any) -> FencedSyncJobMutation:
    """Decode an ownership check whose successful operation has no job JSON."""
    if not isinstance(response, (list, tuple)) or not response:
        raise RuntimeError('sync job fenced mutation returned an invalid Redis response')

    try:
        outcome = FencedSyncJobMutationOutcome(_as_redis_text(response[0]))
    except ValueError as error:
        raise RuntimeError('sync job fenced mutation returned an unknown Redis outcome') from error
    return FencedSyncJobMutation(outcome)


def fenced_update_sync_job(
    job_id: str,
    run_lock_token: str,
    updates: Dict[str, Any],
    *,
    now: Optional[float] = None,
    allowed_current_statuses: Optional[Set[str]] = None,
) -> FencedSyncJobMutation:
    """Atomically apply ``updates`` only while ``run_lock_token`` still owns a job.

    Python owns JSON parsing/merging so it can preserve array-vs-object shapes.
    The Lua boundary only compares the current run token and exact raw job JSON
    before atomically replacing it and refreshing the normal job retention TTL.
    A concurrent write causes a bounded Python rebase; a stale/missing owner is
    deliberately observable rather than collapsed into a missing job, so callers
    can stop before publishing durable side effects for a worker that lost its
    lease. ``allowed_current_statuses`` is evaluated immediately before the
    raw-JSON CAS. Because the Lua script requires the exact raw JSON read by
    Python, a concurrent state change conflicts and re-evaluates this guard
    without parsing JSON in Lua (which would corrupt empty arrays).
    """
    payload = dict(updates)
    payload['updated_at'] = time.time() if now is None else now
    lock_key = _key(f'{RUN_LOCK_KEY_PREFIX}{job_id}')
    job_key = _key(f'{JOB_KEY_PREFIX}{job_id}')

    raw_value = r.get(job_key)
    if raw_value is None:
        # Let the script report lock ownership before declaring the job absent.
        initial = _decode_fenced_mutation(
            r.eval(
                _FENCED_JOB_MUTATION_SCRIPT,
                2,
                lock_key,
                job_key,
                run_lock_token,
                '',
                '',
                JOB_TTL_SECONDS,
            )
        )
        if initial.outcome is not FencedSyncJobMutationOutcome.CONFLICT:
            return initial
        current_raw = initial.raw_job
        current_job = initial.job
    else:
        current_raw = _as_redis_text(raw_value)
        try:
            decoded = json.loads(current_raw)
        except (TypeError, ValueError, json.JSONDecodeError):
            return FencedSyncJobMutation(FencedSyncJobMutationOutcome.INVALID_JOB)
        if not isinstance(decoded, dict):
            return FencedSyncJobMutation(FencedSyncJobMutationOutcome.INVALID_JOB)
        current_job = cast(Dict[str, Any], decoded)

    if current_raw is None or current_job is None:
        return FencedSyncJobMutation(FencedSyncJobMutationOutcome.INVALID_JOB)

    mutation = FencedSyncJobMutation(FencedSyncJobMutationOutcome.CONFLICT)
    for _ in range(_FENCED_JOB_MUTATION_MAX_RETRIES):
        current_status = current_job.get('status')
        # No worker path may ever overwrite a terminal result, even while it
        # still owns the Redis token. This is separate from owner fencing:
        # cleanup can fail after a terminal write, and that failure must not
        # resurrect the job into queued/failed/progress state.
        if current_status in TERMINAL_STATUSES or (
            allowed_current_statuses is not None and current_status not in allowed_current_statuses
        ):
            return FencedSyncJobMutation(FencedSyncJobMutationOutcome.INVALID_STATE, current_job, current_raw)
        next_job = dict(current_job)
        next_job.update(payload)
        _compact_terminal_job(next_job)
        next_raw = json.dumps(next_job, default=str, separators=(',', ':'))
        mutation = _decode_fenced_mutation(
            r.eval(
                _FENCED_JOB_MUTATION_SCRIPT,
                2,
                lock_key,
                job_key,
                run_lock_token,
                current_raw,
                next_raw,
                _job_retention_seconds(next_job),
            )
        )
        if mutation.outcome is not FencedSyncJobMutationOutcome.CONFLICT:
            if mutation.applied:
                _cleanup_terminal_segments(job_id, mutation.job)
            return mutation
        if mutation.raw_job is None or mutation.job is None:
            return FencedSyncJobMutation(FencedSyncJobMutationOutcome.INVALID_JOB)
        current_raw = mutation.raw_job
        current_job = mutation.job

    return mutation


def fenced_mark_job_processing(
    job_id: str,
    run_lock_token: str,
    *,
    now: Optional[float] = None,
) -> FencedSyncJobMutation:
    """Transition a job to processing only while its worker still owns it."""
    started_at = time.time() if now is None else now
    return fenced_update_sync_job(
        job_id,
        run_lock_token,
        {
            'status': 'processing',
            'started_at': started_at,
            # The budget-deferral marker guards the planned-silence window
            # while the delayed replacement waits; the delivery that is now
            # running IS that replacement arriving, so its transition to
            # processing retires the marker instead of leaving it to expire.
            'deferred_until': None,
        },
        now=started_at,
        allowed_current_statuses={'queued', 'processing'},
    )


def mark_job_processing(job_id: str) -> Optional[Dict[str, Any]]:
    """Transition job from queued to processing."""
    return update_sync_job(
        job_id,
        {
            'status': 'processing',
            'started_at': time.time(),
            'deferred_until': None,
        },
    )


def _sync_job_finalization_updates(
    result: Dict[str, Any], *, completed_at: float
) -> tuple[str, int, int, Dict[str, Any]]:
    """Build the one terminal-state patch shared by fenced and legacy callers."""
    failed = result.get('failed_segments', 0)
    total = result.get('total_segments', 0)

    if total > 0 and failed >= total:
        status = 'failed'
    elif failed > 0:
        status = 'partial_failure'
    else:
        status = 'completed'

    # Propagate error info when all segments fail so the app gets a meaningful message
    error: Optional[str] = None
    if status == 'failed':
        errors = result.get('errors', [])
        if errors:
            error = f'All {total} segments failed. First error: {errors[0]}'
        else:
            error = f'All {total} segments failed processing'

    return (
        status,
        total,
        failed,
        {
            'status': status,
            'completed_at': completed_at,
            'result': result,
            'successful_segments': max(0, total - failed),
            'failed_segments': failed,
            'processed_segments': total,
            'error': error,
            'reason_code': (
                'stt_invalid_input' if status == 'failed' and result.get('reason_code') == 'stt_invalid_input' else None
            ),
        },
    )


def _publish_end_checkpoint(finalized, result, status, total):
    if status == 'completed' and finalized.get('end_id'):
        from utils.conversations.end_checkpoint_receipt import batch_completed

        batch_completed(finalized, result, total)


def _log_sync_job_finalized(
    *,
    finalized: Dict[str, Any],
    result: Dict[str, Any],
    status: str,
    total: int,
    failed: int,
    job_id: Optional[str] = None,
    attempt_ref: Optional[str] = None,
    failure_phase: Optional[str] = None,
    failure_class: Optional[str] = None,
    failure_subtype: Optional[str] = None,
) -> None:
    default_outcome = 'success' if status == 'completed' else status
    outcome = result.get('outcome', default_outcome)
    lane = finalized.get('lane', 'unknown')
    provider = result.get('provider', 'unknown')
    model = result.get('model', 'unknown')
    logger.info(
        'event=sync_transcription_job_finalized status=%s outcome=%s '
        'provider=%s model=%s lane=%s total_segments=%d failed_segments=%d '
        'job_ref=%s attempt_ref=%s failure_phase=%s failure_class=%s failure_subtype=%s',
        status,
        outcome if outcome in _SYNC_JOB_OUTCOMES else 'upstream_error',
        provider if provider in _SYNC_PROVIDERS else 'unknown',
        model if model in _SYNC_MODELS else 'unknown',
        lane if lane in _SYNC_LANES else 'unknown',
        total,
        failed,
        bounded_correlation_ref(job_id),
        bounded_correlation_ref(attempt_ref),
        bounded_sync_phase(failure_phase),
        bounded_exception_class(failure_class),
        bounded_sync_assignment_subtype(failure_subtype),
    )


def finalize_sync_job(
    job_id: str,
    result: Dict[str, Any],
    *,
    attempt_ref: Optional[str] = None,
    failure_phase: Optional[str] = None,
    failure_class: Optional[str] = None,
    failure_subtype: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Finalize a sync job with a truthful terminal status.

    ``completed`` is reserved for batches where every speech-eligible segment
    succeeded (including the valid zero-segment result produced when VAD finds
    no speech). Any segment failure keeps the job visibly retryable as either
    ``partial_failure`` or ``failed``.

    The diagnostic kwargs are logging-only: they join the terminal log line to
    the worker attempt and first-failure phase/class/subtype but are never
    written into the stored result or returned document.
    """
    status, total, failed, updates = _sync_job_finalization_updates(result, completed_at=time.time())
    dead_letter = status in ('failed', 'partial_failure')
    if dead_letter:
        _backfill_dead_letter_pending(job_id, get_sync_job(job_id), result.get('reason_code'))

    finalized = update_sync_job(job_id, updates)
    if finalized is not None:
        if dead_letter:
            _backfill_dead_letter_confirmed(job_id, finalized)
        _publish_end_checkpoint(finalized, result, status, total)
        _log_sync_job_finalized(
            finalized=finalized,
            result=result,
            status=status,
            total=total,
            failed=failed,
            job_id=job_id,
            attempt_ref=attempt_ref,
            failure_phase=failure_phase,
            failure_class=failure_class,
            failure_subtype=failure_subtype,
        )
    return finalized


def _fenced_finalize_sync_job(
    job_id: str,
    run_lock_token: str,
    result: Dict[str, Any],
    *,
    now: Optional[float] = None,
    allowed_current_statuses: Set[str],
    attempt_ref: Optional[str] = None,
    failure_phase: Optional[str] = None,
    failure_class: Optional[str] = None,
    failure_subtype: Optional[str] = None,
) -> FencedSyncJobMutation:
    """Publish a terminal result only while the caller retains the run lock.

    Durable terminal side effects must follow only when the returned mutation
    is :attr:`FencedSyncJobMutation.applied`; a stale worker must leave the
    newer owner's status and retry material untouched.
    """
    completed_at = time.time() if now is None else now
    status, total, failed, updates = _sync_job_finalization_updates(result, completed_at=completed_at)
    dead_letter = status in ('failed', 'partial_failure')
    if dead_letter:
        _backfill_dead_letter_pending(job_id, get_sync_job(job_id), result.get('reason_code'))
    mutation = fenced_update_sync_job(
        job_id,
        run_lock_token,
        updates,
        now=completed_at,
        allowed_current_statuses=allowed_current_statuses,
    )
    if mutation.applied and mutation.job is not None:
        if dead_letter:
            _backfill_dead_letter_confirmed(job_id, mutation.job)
        _publish_end_checkpoint(mutation.job, result, status, total)
        _log_sync_job_finalized(
            finalized=mutation.job,
            result=result,
            status=status,
            total=total,
            failed=failed,
            job_id=job_id,
            attempt_ref=attempt_ref,
            failure_phase=failure_phase,
            failure_class=failure_class,
            failure_subtype=failure_subtype,
        )
    return mutation


def fenced_finalize_sync_job(
    job_id: str,
    run_lock_token: str,
    result: Dict[str, Any],
    *,
    now: Optional[float] = None,
    attempt_ref: Optional[str] = None,
    failure_phase: Optional[str] = None,
    failure_class: Optional[str] = None,
    failure_subtype: Optional[str] = None,
) -> FencedSyncJobMutation:
    """Publish ordinary worker terminal work only from the processing state."""
    return _fenced_finalize_sync_job(
        job_id,
        run_lock_token,
        result,
        now=now,
        allowed_current_statuses={'processing'},
        attempt_ref=attempt_ref,
        failure_phase=failure_phase,
        failure_class=failure_class,
        failure_subtype=failure_subtype,
    )


def fenced_finalize_sync_job_from_durable_ledger(
    job_id: str,
    run_lock_token: str,
    result: Dict[str, Any],
    *,
    now: Optional[float] = None,
    attempt_ref: Optional[str] = None,
    failure_phase: Optional[str] = None,
    failure_class: Optional[str] = None,
    failure_subtype: Optional[str] = None,
) -> FencedSyncJobMutation:
    """Converge a validated content-ledger completion after a task retry.

    The caller must already have a current run-lock and a valid completed
    ledger result. Unlike normal worker finalization, its Redis job may have
    been deliberately reset to ``queued`` before Cloud Tasks redelivered it.
    """
    return _fenced_finalize_sync_job(
        job_id,
        run_lock_token,
        result,
        now=now,
        allowed_current_statuses={'queued', 'processing'},
        attempt_ref=attempt_ref,
        failure_phase=failure_phase,
        failure_class=failure_class,
        failure_subtype=failure_subtype,
    )


def mark_job_completed(job_id: str, result: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Compatibility alias for callers not yet migrated to ``finalize_sync_job``."""
    return finalize_sync_job(job_id, result)


def mark_job_failed(
    job_id: str,
    error: str,
    *,
    reason_code: Optional[str] = None,
    retry_after: Optional[int] = None,
) -> Optional[Dict[str, Any]]:
    """Mark job as failed with error message."""
    _backfill_dead_letter_pending(job_id, get_sync_job(job_id), reason_code)
    finalized = update_sync_job(
        job_id,
        {
            'status': 'failed',
            'completed_at': time.time(),
            'error': error,
            'reason_code': reason_code,
            'failure_stage': sync_stage.current_stage(),
            'retry_after': retry_after,
        },
    )
    if finalized is not None:
        _backfill_dead_letter_confirmed(job_id, finalized)
    return finalized


def fenced_mark_job_failed(
    job_id: str,
    run_lock_token: str,
    error: str,
    *,
    reason_code: Optional[str] = None,
    retry_after: Optional[int] = None,
    now: Optional[float] = None,
) -> FencedSyncJobMutation:
    """Publish an explicit failure only while the caller retains the run lock."""
    completed_at = time.time() if now is None else now
    _backfill_dead_letter_pending(job_id, get_sync_job(job_id), reason_code)
    mutation = fenced_update_sync_job(
        job_id,
        run_lock_token,
        {
            'status': 'failed',
            'completed_at': completed_at,
            'error': error,
            'reason_code': reason_code,
            'failure_stage': sync_stage.current_stage(),
            'retry_after': retry_after,
        },
        now=completed_at,
        allowed_current_statuses={'queued', 'processing'},
    )
    if mutation.applied:
        _backfill_dead_letter_confirmed(job_id, mutation.job)
    return mutation


def mark_job_queued_for_retry(job_id: str, attempt: int, error: str) -> Optional[Dict[str, Any]]:
    """Reset a job to 'queued' before a Cloud Tasks retry.

    Queued jobs are exempt from stale finalization, so app polling during a
    retry backoff cannot flip a pending Cloud Tasks retry to terminal failed.
    """
    return update_sync_job(
        job_id,
        {
            'status': 'queued',
            'attempt': attempt,
            'last_error': error,
        },
    )


def fenced_mark_job_queued_for_retry(
    job_id: str,
    run_lock_token: str,
    attempt: int,
    error: str,
    *,
    now: Optional[float] = None,
) -> FencedSyncJobMutation:
    """Return a job to the Cloud Tasks queue only while its owner is current."""
    return fenced_update_sync_job(
        job_id,
        run_lock_token,
        {
            'status': 'queued',
            'attempt': attempt,
            'last_error': error,
        },
        now=now,
        allowed_current_statuses={'queued', 'processing'},
    )


_ACQUIRE_LOCK_WITH_EPOCH_SCRIPT = """
if redis.call('get', KEYS[1]) ~= false then
    return {0}
end
local epoch = redis.call('incr', KEYS[2])
local token = tostring(epoch) .. ':' .. ARGV[1]
local acquired = redis.call('set', KEYS[1], token, 'NX', 'EX', ARGV[2])
if not acquired then
    return {0}
end
return {1, token, tostring(epoch)}
"""


def get_sync_job_run_lock_epoch(token: str) -> int:
    """Extract the monotonic lease epoch from an opaque run-lock token.

    Plain UUID tokens are a bounded pre-rollout compatibility case. They map to
    epoch zero, so the first epoch-aware replacement always supersedes them in
    the Firestore ledger fence.
    """
    epoch_text, separator, _ = token.partition(':')
    if not separator:
        return 0
    try:
        epoch = int(epoch_text)
    except ValueError:
        return 0
    return epoch if epoch > 0 else 0


def try_acquire_job_run_lock(job_id: str, lease_seconds: int = RUN_LOCK_TTL_SECONDS) -> Optional[str]:
    """Acquire a generic compare-delete run lock, or return ``None`` if held.

    Audio merge and account-deletion tasks share this primitive but do not have
    a Firestore sync-content ledger, so they deliberately do not allocate a
    durable lease epoch.
    """
    token = str(uuid.uuid4())
    acquired = r.set(_key(f'{RUN_LOCK_KEY_PREFIX}{job_id}'), token, nx=True, ex=lease_seconds)
    return token if acquired else None


def try_acquire_sync_job_run_lock(job_id: str) -> Optional[str]:
    """Acquire a sync job run lock with a monotonically increasing token.

    The epoch counter intentionally has no expiry: a ledger entry can outlive
    the Redis lock, so resetting an epoch while that entry remains would allow
    a delayed old bind to win a durable ownership race. Existing callers keep
    using the opaque token for renew/release/fenced job mutations.
    """
    response = r.eval(
        _ACQUIRE_LOCK_WITH_EPOCH_SCRIPT,
        2,
        _key(f'{RUN_LOCK_KEY_PREFIX}{job_id}'),
        _key(f'{RUN_LOCK_EPOCH_KEY_PREFIX}{job_id}'),
        str(uuid.uuid4()),
        RUN_LOCK_TTL_SECONDS,
    )
    if not isinstance(response, (list, tuple)) or not response:
        raise RuntimeError('sync job run-lock acquisition returned an invalid Redis response')
    acquired = _as_redis_text(response[0])
    if acquired != '1':
        return None
    if len(response) < 2:
        raise RuntimeError('sync job run-lock acquisition omitted its token')
    token = _as_redis_text(response[1])
    if get_sync_job_run_lock_epoch(token) <= 0:
        raise RuntimeError('sync job run-lock acquisition returned an invalid epoch token')
    return token


def delete_sync_job_run_lock_epoch(job_id: str) -> None:
    """Retire a sync epoch only after its durable ledger becomes terminal/retryable.

    Do not call this when releasing a live lock or resetting a Cloud Tasks
    retry: a delayed executor may still resume and needs the next owner to have
    a greater epoch. Normal terminal/retired-claim paths clean it up; crashes
    leave a harmless counter rather than ever resetting a live generation.
    """
    try:
        r.delete(_key(f'{RUN_LOCK_EPOCH_KEY_PREFIX}{job_id}'))
    except Exception as error:
        # A retained counter is safe; resetting it after a terminal result is
        # an optimization only, never a reason to disturb that result.
        logger.warning('sync job run-lock epoch cleanup failed for %s: %s', job_id, type(error).__name__)


_RELEASE_LOCK_SCRIPT = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
end
return 0
"""

_RENEW_LOCK_SCRIPT = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('expire', KEYS[1], ARGV[2])
end
return 0
"""


def renew_job_run_lock(job_id: str, token: str, lease_seconds: int = RUN_LOCK_TTL_SECONDS) -> bool:
    """Renew a run lease only when *token* still owns it.

    Redis errors deliberately propagate: a caller must distinguish an
    unavailable lease store from a successful renewal, and must never extend a
    possibly stolen lock with an unconditional ``EXPIRE``.
    """
    return bool(
        r.eval(
            _RENEW_LOCK_SCRIPT,
            1,
            _key(f'{RUN_LOCK_KEY_PREFIX}{job_id}'),
            token,
            lease_seconds,
        )
    )


def release_job_run_lock(job_id: str, token: str) -> None:
    """Release the run lock if we still own it (compare-and-delete).

    Best-effort: on Redis failure the lock simply expires via its TTL and a
    duplicate delivery in the meantime gets 409-retried.
    """
    try:
        r.eval(_RELEASE_LOCK_SCRIPT, 1, _key(f'{RUN_LOCK_KEY_PREFIX}{job_id}'), token)
    except Exception as e:
        logger.warning('release_job_run_lock failed for %s: %s', job_id, e)


def release_job_run_lock_strict(job_id: str, token: str) -> bool:
    """Confirmed compare-and-delete for callers that must prove the release.

    Unlike :func:`release_job_run_lock` the EVAL's result is returned and
    Redis errors propagate: ``True`` only when this token's lock key was
    actually deleted. A caller that hands a redelivery a retry-only
    obligation must not report success while the lock silently survives to
    its TTL — every queue retry would then deflect off a 409 the caller
    believed impossible.
    """
    return bool(r.eval(_RELEASE_LOCK_SCRIPT, 1, _key(f'{RUN_LOCK_KEY_PREFIX}{job_id}'), token))


def add_processed_segment(job_id: str, segment_path: str) -> None:
    """Record a segment as fully processed (conversation written) for this job.

    Lets a Cloud Tasks retry skip segments that already landed. Best-effort:
    on failure the retry falls back to the timestamp-based segment dedup.
    """
    try:
        key = _key(f'{PROCESSED_SEGMENTS_KEY_PREFIX}{job_id}')
        r.sadd(key, segment_path)
        r.expire(key, JOB_TTL_SECONDS)
    except Exception as e:
        logger.warning('add_processed_segment failed for %s: %s', job_id, e)


_FENCED_ADD_PROCESSED_SEGMENT_SCRIPT = """
local owner = redis.call('get', KEYS[1])
if owner == false then
    return {'missing_owner'}
end
if owner ~= ARGV[1] then
    return {'stale_owner'}
end
redis.call('sadd', KEYS[2], ARGV[2])
redis.call('expire', KEYS[2], ARGV[3])
return {'applied'}
"""


def add_processed_segment_if_run_owner(
    job_id: str,
    run_lock_token: str,
    segment_path: str,
) -> FencedSyncJobMutation:
    """Record a processed segment only while the task still owns its run.

    Unlike the legacy best-effort ledger helper, callers must treat every
    non-applied result as an ownership loss and avoid marking retry material as
    complete. The owner comparison, ``SADD``, and retention refresh share one
    Redis script so a resumed stale worker cannot poison a newer retry's skip
    ledger.
    """
    return _decode_fence_only_mutation(
        r.eval(
            _FENCED_ADD_PROCESSED_SEGMENT_SCRIPT,
            2,
            _key(f'{RUN_LOCK_KEY_PREFIX}{job_id}'),
            _key(f'{PROCESSED_SEGMENTS_KEY_PREFIX}{job_id}'),
            run_lock_token,
            segment_path,
            JOB_TTL_SECONDS,
        )
    )


def get_processed_segments(job_id: str) -> Set[str]:
    """Return segment paths already processed for this job."""
    try:
        members = r.smembers(_key(f'{PROCESSED_SEGMENTS_KEY_PREFIX}{job_id}'))
        decoded: Set[str] = set()
        for m in cast(Set[Any], members):
            if isinstance(m, bytes):
                decoded.add(m.decode())
            else:
                decoded.add(str(m))
        return decoded
    except Exception as e:
        logger.warning('get_processed_segments failed for %s: %s', job_id, e)
        return set()


def was_marked_once(job_id: str, tag: str) -> bool:
    """Read side of try_mark_once; strict bool, fails closed on Redis error.

    A read drives decisions (the sync empty-success guard), not idempotent
    side effects, so an unreadable marker reports absent instead of assuming
    the side effect already ran.
    """
    try:
        return bool(r.get(_key(f'{ONCE_KEY_PREFIX}{job_id}:{tag}')))
    except Exception as e:
        logger.warning('was_marked_once failed for %s:%s: %s', job_id, tag, e)
        return False


def try_mark_once(job_id: str, tag: str) -> bool:
    """SETNX guard so per-job side effects (fair-use metering, usage recording)
    run at most once across Cloud Tasks retries.

    Fails OPEN (returns True on Redis error) to match the metering functions'
    own fail-open posture — better to occasionally double-count than to
    silently never count.
    """
    # Billing/fair-use and unknown future guards retain the full job window.
    # Short metric retention may duplicate telemetry on a delayed retry but
    # cannot repeat usage charging or customer-visible processing.
    metric_only = tag == 'terminal_outcome_metric' or tag.startswith('segment_outcome:')
    ttl = _retention_seconds(METRIC_ONCE_TTL_ENV) if metric_only else JOB_TTL_SECONDS
    try:
        return bool(r.set(_key(f'{ONCE_KEY_PREFIX}{job_id}:{tag}'), '1', nx=True, ex=ttl))
    except Exception as e:
        logger.warning('try_mark_once failed for %s:%s: %s', job_id, tag, e)
        return True


def pending_sync_jobs(uid: str, *, listed_conversation_ids: set[str] | None = None) -> list[dict[str, Any]]:
    """Read at most 100 owner-indexed Redis jobs, without scanning global keys."""
    enabled = ownership_enabled(uid)
    represented = set(listed_conversation_ids or ())
    seen_recordings: set[tuple[str, str]] = {('conversation', cid) for cid in represented}
    index_key = _key(f'pending_sync_jobs:{uid}')
    ids = r.zrevrange(index_key, 0, 99) or []
    result = []
    for raw_id in ids:
        job_id = raw_id.decode() if isinstance(raw_id, bytes) else raw_id
        job = get_sync_job(job_id)
        if not job or job.get('uid') != uid or job.get('status') not in {'queued', 'processing'}:
            r.zrem(index_key, job_id)
            continue
        start = job.get('started_at') or job['created_at']
        job_result = job.get('result') or {}
        conversations = sorted(
            set(job_result.get('new_memories') or []) | set(job_result.get('updated_memories') or [])
        )
        recording_count = 1
        if enabled:
            target = job.get('target_conversation_id')
            if target:
                conversations = sorted(set(conversations) | {target})
            # Suppress only a completely represented job. Empty and partial
            # ownership cannot prove that its remaining recordings are listed.
            if listed_conversation_ids is not None and conversations and set(conversations).issubset(represented):
                continue
            # Several chunk uploads may still be separate jobs for one recording.
            # Dedupe representation only; raw writer-lease readers keep every job.
            recording_ids = job.get('recording_ids') or []
            keys = (
                {('recording', rid) for rid in recording_ids}
                if recording_ids
                else {('conversation', cid) for cid in conversations}
            )
            recording_count = len(keys) or 1
            if listed_conversation_ids is not None and keys:
                unseen = keys - seen_recordings
                if not unseen:
                    continue
                recording_count = len(unseen)
                seen_recordings.update(unseen)
            if listed_conversation_ids is not None:
                conversations = [cid for cid in conversations if cid not in represented]
        result.append(
            {
                'id': 'sync:' + job_id,
                'kind': 'sync_job',
                'state': 'queued' if job['status'] == 'queued' else 'transcribing',
                'conversation_ids': conversations,
                **({'recording_count': recording_count} if enabled else {}),
                'started_at': datetime.fromtimestamp(start, timezone.utc),
                'duration_seconds': 0,
                'updated_at': datetime.fromtimestamp(job['updated_at'], timezone.utc),
            }
        )
    return result
