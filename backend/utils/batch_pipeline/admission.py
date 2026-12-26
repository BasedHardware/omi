"""Backend-only spend policy RPC. GPU images must not import Redis/provider code."""

from utils.observability.stt_cap_dispatch import (
    BATCH_ADMISSION_STAGE_SECONDS,
    DispatchPath,
    DispatchReason,
    record_decision,
)

import asyncio
import logging
import math
import time

from config.stt_cap_dispatch import offline_admission_enabled as cap_dispatch_enabled
from config import deleted_time
from config.sync_telemetry import bounded_exception_class
from config.batch_pipeline import allowance_hold_retry_seconds, batched_recheck_enabled
from utils.stt import server_text
from utils.stt_cap_dispatch import sync_admission
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.deleted_time import scoped_spans
from database.batch_pipeline_recovery_fence import RetainedCapture, check_record_retention
from database.batch_pipeline_legacy_period import FIELD as LEGACY_PERIOD_FIELD, legacy_period, stamped_period
from utils.batch_pipeline.scheduler import owns_lease
from utils.observability.deleted_time import Site, observe as observe_deleted_time
from utils.fair_use import get_hard_restriction_status, is_daily_audio_ceiling_exceeded
from utils.executors import db_executor, run_blocking
from utils.sync.backfill import reserve_backfill_speech, retry_after_next_utc_day

logger = logging.getLogger(__name__)
# Leave transport/serialization headroom under the running worker's 5s timeout.
AUTHORIZE_SECONDS = 4.0
# A worker that advertises a longer client timeout (X-Omi-Admission-Seconds)
# gets up to this deadline; workers that send nothing keep AUTHORIZE_SECONDS.
MAX_AUTHORIZE_SECONDS = 8.0
# Match the worker's capped call size even for older clients that send larger flights.
_ADMISSION_WIDTH = 4
# A unit whose upload intake is gone and that carries no positive duration of
# its own can never be priced; it parks for the longest retry a receipt allows
# instead of re-leasing every 300 s as an unevaluated decision.
INTAKE_MISSING_HOLD_SECONDS = 86400
INTAKE_MISSING = 'intake_missing'
# Longer than the merge waits for a unit in front, so the owner's later sound passes one that waits here.
DELETED_TIME_HOLD_SECONDS = 3600
# An owner whose deleted time answers slower than this comes back in the next round and costs the others nothing.
DELETED_TIME_READ_SECONDS = 1.0


def _positive_seconds(value: object) -> float:
    """``value`` as finite positive seconds, else 0.0 (absent, malformed, zero or negative)."""
    if isinstance(value, bool):
        return 0.0
    try:
        seconds = float(value)  # pyright: ignore[reportArgumentType]
    except (TypeError, ValueError):
        return 0.0
    return seconds if math.isfinite(seconds) and seconds > 0 else 0.0


def admitted_as_byok(job: object) -> bool:
    """Admission decides funding once (contract (c)): a BYOK unit is never re-held at GPU dispatch.

    The dispatch re-check runs without the user's keys or BYOK consent, so for a BYOK owner it
    would hold the unit on every lease. Only the admission-time policy snapshot can say BYOK;
    a missing or malformed policy keeps today's re-check (fail closed). An owner on the
    no-server-text list is always re-checked, and the re-check holds the unit.
    """
    policy = job.get('policy') if isinstance(job, dict) else None  # pyright: ignore[reportUnknownMemberType]
    return (
        isinstance(job, dict)
        and isinstance(policy, dict)
        and policy.get('provider_reason') == 'byok'
        and not server_text.refused(job.get('owner_id'))
    )


class LegacyWaiver:
    """Pre-rollover stock skips the current month's allowance re-check (SCA-6157).

    Create one per recovery pass and call it only where the allowance check would
    otherwise run. The first waived check counts ``legacy_period`` once; later
    checks in the same pass waive without counting again. ``period`` is the
    billing month the pass's paid intent records. Fair-use, privacy and vendor
    gates are separate.
    """

    def __init__(self, job: object, path: DispatchPath):
        self.period = legacy_period(job)
        self.owner_id = job.get('owner_id') if isinstance(job, dict) else None
        self.path = path
        self.counted = False

    def __call__(self) -> bool:
        if self.period is None or server_text.refused(self.owner_id):
            return False
        if not self.counted:
            record_decision(self.path, True, DispatchReason.LEGACY_PERIOD)
            self.counted = True
        return True


def deadline_seconds(requested: str | float | None) -> float:
    """One call's deadline: the worker's advertised budget clamped to [AUTHORIZE_SECONDS, MAX_AUTHORIZE_SECONDS]."""
    try:
        value = float(requested) if requested is not None else None
    except (TypeError, ValueError):
        value = None
    if value is None or not math.isfinite(value):
        return AUTHORIZE_SECONDS
    return min(MAX_AUTHORIZE_SECONDS, max(AUTHORIZE_SECONDS, value))


def batch_admission(job: dict, seconds: float, provider: str, *, path: DispatchPath) -> tuple[bool, str]:
    """Spend gate with its bounded DispatchReason surfaced for the durable per-unit record."""
    if admitted_as_byok(job):
        return record_decision(path, True, DispatchReason.BYOK), DispatchReason.BYOK.value
    if legacy_period(job) is not None and not server_text.refused(job['owner_id']):
        # Pre-rollover stock is billed to its (already closed) capture month, so the
        # current month's allowance is not the budget it spends (SCA-6157).
        return record_decision(path, True, DispatchReason.LEGACY_PERIOD), DispatchReason.LEGACY_PERIOD.value
    return sync_admission(job['owner_id'], seconds, provider, lane='batch', path=path)


def _privacy_identity(job):
    sources = (job.get('conversation_id'), job.get('capture_source_conversation_id'))
    return job['owner_id'], tuple(value for value in sources if value), job.get('privacy_generation')


def _read_batch(tx, leases, current):
    """One snapshot. Only read intakes for active leases that passed their own privacy fence."""
    prefetch = getattr(tx, '_prefetch', None)
    if prefetch:
        prefetch('jobs', [lease['segment_id'] for lease in leases])
    checked, ready, blocked = {}, [], {}
    for lease in leases:
        job = tx.get('jobs', lease['segment_id'])
        if not owns_lease(job, lease['token'], current):
            continue
        identity = _privacy_identity(job)
        if identity not in checked:
            try:
                tx.check_privacy(*identity)
            except BatchPrivacyBlocked:
                checked[identity] = False
            else:
                checked[identity] = True
        if not checked[identity]:
            blocked[lease['segment_id']] = 'privacy_blocked'
            continue
        try:
            check_record_retention(tx, job)
        except RetainedCapture:
            blocked[lease['segment_id']] = 'retained_without_transcription'
            continue
        binding = job.get('projection_binding') or {}
        ready.append((lease, job, binding, legacy_period(job), stamped_period(job)))

    if prefetch:
        prefetch('intakes', [binding.get('job_id', 'missing') for _, _, binding, _, _ in ready])
    groups = {}
    for lease, job, binding, legacy, stamped in ready:
        intake = tx.get('intakes', binding.get('job_id', 'missing'))
        groups.setdefault(job['owner_id'], []).append((lease, job, binding, intake, legacy, stamped))
    return groups, blocked


def _deleted_time_verdict(spans, job: dict, now: float) -> deleted_time.Verdict:
    trusted = job.get('capture_time_trust') != 'untrusted' and not job.get('capture_clock_reset')
    start, seconds = _positive_seconds(job.get('capture_at')), _positive_seconds(job.get('duration_seconds'))
    return deleted_time.judge(spans, start, seconds, trusted=trusted, now=now)


async def authorize(
    store,
    leases: list[dict],
    *,
    now: float | None = None,
    budget: str | float | None = None,
    vocabularies=None,
) -> dict:
    """Return completed decisions within the call's deadline; unfinished work never gets an allow.

    ``vocabularies`` (an ``admission_vocabulary.VocabularyCache``, only when the worker
    asked for them) adds ``vocabularies: {owner_id: {hash, phrases}}`` for owners with
    an allowed lease. Loads start beside policy and are awaited only after every
    decision is final, briefly and never past the deadline; a miss omits the owner.

    Keep each owner's leases serial: fresh funding/fair-use is check-then-act,
    not an atomic reservation. Only disjoint owners may overlap.
    Cancelling an executor await cannot stop an in-flight Redis/Firestore RPC
    (including transaction retries/commit). It can finish conservatively, but
    cannot schedule another stage or mutate this receipt after the deadline.
    """
    current = time.time() if now is None else now
    deadline = time.monotonic() + deadline_seconds(budget)
    allowed, retries, held_reason = [], {lease['segment_id']: 30 for lease in leases}, {}
    observations = []
    owner_of: dict[str, str] = {}

    async def stage(name, fn, *args, **kwargs):
        # Check in the executor too: a queued call must not start after expiry.
        def run():
            if time.monotonic() >= deadline:
                raise TimeoutError('admission deadline')
            return fn(*args, **kwargs)

        with BATCH_ADMISSION_STAGE_SECONDS.labels(stage=name).time():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('admission deadline')
            result = await asyncio.wait_for(run_blocking(db_executor, run), timeout=remaining)
            # A dependency may return at the boundary before the timer runs.
            if time.monotonic() >= deadline:
                raise TimeoutError('admission deadline')
            return result

    read_only = getattr(store, 'run_read_only', None)
    # SCA-5987 PR A: an owner's already-sealed leases that passed policy wait here for one
    # shared read-only fence when that owner's serial pass ends, instead of one transaction
    # each. Owners stay independent, so a slow owner never delays another's receipt.
    # None keeps the per-lease path.
    pending = {} if read_only is not None and batched_recheck_enabled() else None

    def settle(segment, approved, idle, observed):
        if approved and time.monotonic() < deadline:
            allowed.append(segment)
            retries.pop(segment, None)
            if not idle:
                observations.append(observed())
        else:
            retries[segment] = 30

    async def snapshot_stage(body):
        if read_only is None:
            return await stage('read', store.run, body)
        return await stage('read', read_only, body, deadline=deadline)

    def in_scope(uid):
        with BATCH_ADMISSION_STAGE_SECONDS.labels(stage='scope').time():
            if time.monotonic() >= deadline:
                raise TimeoutError('admission deadline')
            enabled = cap_dispatch_enabled(uid, 'batch')
            if time.monotonic() >= deadline:
                raise TimeoutError('admission deadline')
            return enabled

    async def evaluate(lease, job, binding, intake, legacy, stamped):
        segment, token = lease['segment_id'], lease['token']
        unevaluated = 'other'
        try:
            # First: idle work and a host without the spend gate must stop as well.
            stopped = server_text.refusal(job['owner_id'])
            if stopped is not None:
                record_decision(DispatchPath.BATCH_GPU, False, stopped)
                retries[segment] = (
                    allowance_hold_retry_seconds(gpu=True) if stopped is DispatchReason.SERVER_TEXT_OFF else 60
                )
                held_reason[segment] = stopped.value
                return
            # A capture_span upload shares one intake across units of several
            # conversations; a partial erasure or TTL can leave a unit without
            # it. Projection already copes with a missing intake; admission
            # prices from the unit's own durable duration instead (below).
            idle = bool(job.get('idle_backlog'))
            intake_missing = not intake
            duration = 0.0
            if intake_missing and not idle:
                unevaluated = INTAKE_MISSING
                # The upload total is gone with its intake; the unit's own
                # audio length is a durable upper bound for its speech. Without
                # one nothing can price the unit, in either lane: record a
                # bounded hold (long retry) instead of an unevaluated loop.
                # Before the funding gate, which parses the same field.
                duration = _positive_seconds(job.get('duration_seconds'))
                if duration <= 0:
                    retries[segment] = INTAKE_MISSING_HOLD_SECONDS
                    held_reason[segment] = INTAKE_MISSING
                    return
            # Latest admission decision, not a sticky last denial: the same
            # transaction that seals (or defers) the unit records {reason,
            # outcome, at} so an outside reader can tell an exhausted-owner
            # hold from a wedge without inventing an age TTL.
            allow_reason = 'scope_disabled'
            # The unlimited_v2 backfill day cap is enforced only at sync upload
            # admission, so a batch unit never parks on it in staging.
            if idle:
                allow_reason = 'idle_backlog'
            elif in_scope(job['owner_id']):
                permitted, reason = await stage(
                    'funding',
                    batch_admission,
                    job,
                    float(job.get('duration_seconds', 0)),
                    'parakeet',
                    path=DispatchPath.BATCH_GPU,
                )
                if not permitted:
                    # An exhausted allowance/budget is durable until the plan
                    # changes, so the unit parks for the hold window instead of
                    # re-charging the lease cycle at every escalation step.
                    # Transient denials keep the short retry.
                    retries[segment] = (
                        allowance_hold_retry_seconds(gpu=True)
                        if reason
                        in {
                            DispatchReason.ALLOWANCE_EXHAUSTED.value,
                            DispatchReason.BUDGET_EXHAUSTED.value,
                        }
                        else 60
                    )
                    held_reason[segment] = reason
                    return
                allow_reason = reason
            # The recorded sync lane picks the spend policy, not the GPU
            # priority: fresh-lane catch-up leases at RECENT after fresh
            # uploads but keeps the fresh-audio fair-use checks.
            fresh_lane = intake['lane'] == 'fresh' if intake.get('lane') else int(job['priority']) == 0
            # Without its intake a unit's lane is unknown (fresh catch-up also
            # leases at RECENT), so it gets the fresh checks and, unless its
            # priority proves it fresh, the backfill reservation as well.
            if not idle and (fresh_lane or intake_missing):
                # Known overshoot, intentionally unchanged: these fair-use reads
                # are check-then-act with no reservation, and the meter advances
                # only at projection, so in-flight audio is invisible. Each
                # worker replica can admit one batch past an exhausted ceiling;
                # the bound scales with replicas x batch size x unit length.
                # Overlap the independent Redis meter read with the restriction
                # check for this lease only. Preserve restriction precedence.
                restriction, ceiling = await asyncio.gather(
                    stage('restriction', get_hard_restriction_status, job['owner_id']),
                    stage('daily_ceiling', is_daily_audio_ceiling_exceeded, job['owner_id']),
                    return_exceptions=True,
                )
                if isinstance(restriction, BaseException):
                    raise restriction
                restricted, retry_after = restriction
                if restricted:
                    retries[segment] = max(1, min(86400, retry_after or 3600))
                    held_reason[segment] = 'fair_use_restricted'
                    return
                if isinstance(ceiling, BaseException):
                    raise ceiling
                if ceiling:
                    retries[segment] = await stage('retry_day', retry_after_next_utc_day)
                    held_reason[segment] = 'daily_audio_ceiling'
                    return
            if not idle and not fresh_lane:
                # Speech is unknown before GPU VAD. Reserve an upper bound
                # once per content key using the exact existing Redis guard.
                if not intake_missing:
                    duration = float(intake.get('total_audio_seconds', 0))
                if not binding.get('content_id'):
                    unevaluated = 'no_content_id'
                    raise ValueError('durable content duration required for spend admission')
                if not math.isfinite(duration) or duration <= 0:
                    unevaluated = 'zero_duration'
                    raise ValueError('durable content duration required for spend admission')
                reservation = await stage(
                    'backfill_reservation',
                    reserve_backfill_speech,
                    job['owner_id'],
                    # The guard charges a key once. With the intake, one charge
                    # covers the whole upload; without it each unit carries
                    # only its own length, so each charges its own key.
                    f"{binding['content_id']}:unit:{segment}" if intake_missing else binding['content_id'],
                    math.ceil(duration * 1000),
                )
                if not reservation.allowed:
                    retries[segment] = max(1, min(86400, reservation.retry_after or 3600))
                    held_reason[segment] = 'backfill_reservation'
                    return

            def seal(tx):
                if time.monotonic() >= deadline:
                    return False
                latest = tx.get('jobs', segment)
                if not owns_lease(latest, token, time.time() if now is None else current):
                    return False
                check_record_retention(tx, latest)
                latest['compute_admission_token'] = token
                latest['compute_decision'] = {'reason': allow_reason, 'outcome': 'allowed', 'at': current}
                if not idle and legacy is not None and stamped_period(latest) is None:
                    # Never cleared once recorded: audio admitted as legacy stays on its capture month.
                    latest[LEGACY_PERIOD_FIELD] = legacy
                latest.pop('last_policy_hold', None)  # an allow ends the parked hold
                if time.monotonic() >= deadline:
                    return False
                tx.put('jobs', segment, latest)
                return True

            def already_sealed(row):
                decision = row.get('compute_decision')
                return (
                    row.get('compute_admission_token') == token
                    and isinstance(decision, dict)
                    and decision.get('outcome') == 'allowed'
                    and decision.get('reason') == allow_reason
                    and 'last_policy_hold' not in row
                    and (idle or legacy is None or stamped_period(row) is not None)
                    # flush() stamps missing generations and checks a separate journal fence.
                    and row.get('privacy_generation') is not None
                    and row.get('journal_generation') is None
                )

            def recheck(tx, checked=None):
                # Policy can take seconds. Revalidate both the lease and the authority
                # that flush() would check, in a new snapshot after policy has passed.
                latest = tx.get('jobs', segment)
                if not owns_lease(latest, token, time.time() if now is None else current):
                    return False
                if not already_sealed(latest) or _privacy_identity(latest) != _privacy_identity(job):
                    return False
                check_record_retention(tx, latest)
                identity = _privacy_identity(latest)
                if checked is None:
                    tx.check_privacy(*identity)
                else:
                    # Shared snapshot: one authority walk per identity, a refusal isolated to it.
                    if identity not in checked:
                        try:
                            tx.check_privacy(*identity)
                        except BatchPrivacyBlocked as error:
                            checked[identity] = error
                        else:
                            checked[identity] = None
                    if checked[identity] is not None:
                        raise checked[identity]
                return owns_lease(latest, token, time.time() if now is None else current)

            def observed():
                return (
                    job['owner_id'],
                    segment,
                    job.get('duration_seconds', 0),
                    stamped or legacy or intake.get('usage_period'),
                )

            if pending is not None and already_sealed(job):
                pending.setdefault(job['owner_id'], []).append((segment, recheck, idle, observed))
                return
            approved = await snapshot_stage(recheck) if already_sealed(job) else await stage('seal', store.run, seal)
            settle(segment, approved, idle, observed)
        except RetainedCapture:
            held_reason[segment] = 'retained_without_transcription'
        except BatchPrivacyBlocked:
            retries[segment] = 30
            held_reason[segment] = 'privacy_blocked'
        except Exception as error:
            # Policy backend failure is never permission to spend GPU capacity,
            # and never a durable decision either: an unevaluated unit stays
            # unclassified for outside readers (BLIND), not falsely held/allowed.
            retries[segment] = 30
            logger.warning(
                'event=batch_compute_admission_unevaluated exception_class=%s reason=%s',
                bounded_exception_class(error),
                unevaluated,
            )

    async def evaluate_owner(rows):
        for row in rows:
            if time.monotonic() >= deadline:
                break
            await evaluate(*row)
        entries = pending.pop(rows[0][1]['owner_id'], None) if pending is not None and rows else None
        if entries:
            await recheck_pending(entries)

    async def outside_deleted_time(owner_id, rows):
        """The owner's rows that may go on. The others wait, closed, and spend nothing. Only this owner waits for it."""
        if deleted_time.mode() is deleted_time.Mode.OFF:
            return rows
        client = getattr(store, 'customer_client', None) or getattr(store, 'client', None)
        try:
            spans = await asyncio.wait_for(
                stage('deleted_time', scoped_spans, owner_id, firestore_client=client), DELETED_TIME_READ_SECONDS
            )
        except Exception as error:
            observe_deleted_time(Site.GPU, None)
            logger.warning('event=batch_deleted_time_unread exception_class=%s', bounded_exception_class(error))
            return []
        kept = []
        for row in rows if spans else ():
            verdict = _deleted_time_verdict(spans, row[1], current)
            observe_deleted_time(Site.GPU, verdict)
            if verdict is deleted_time.Verdict.KEEP:
                kept.append(row)
            else:
                segment = row[0]['segment_id']
                retries[segment], held_reason[segment] = DELETED_TIME_HOLD_SECONDS, 'privacy_blocked'
        return kept if spans else rows

    async def evaluate_outside_deleted_time(owner_id, rows):
        await evaluate_owner(await outside_deleted_time(owner_id, rows))

    async def evaluate_batch(batch):
        def read(tx):
            return _read_batch(tx, batch, current)

        try:
            groups, blocked = await snapshot_stage(read)
        except Exception as error:
            logger.warning(
                'event=batch_compute_admission_unevaluated exception_class=%s reason=other',
                bounded_exception_class(error),
            )
            return
        held_reason.update(blocked)
        if vocabularies is not None:
            for owner_id, rows in groups.items():
                for row in rows:
                    owner_of[row[0]['segment_id']] = owner_id
            vocabularies.prefetch(groups)
        await asyncio.gather(*(evaluate_outside_deleted_time(*group) for group in groups.items()))

    async def recheck_pending(entries):
        checked = {}

        def recheck_batch(tx):
            prefetch = getattr(tx, '_prefetch', None)
            if prefetch:
                prefetch('jobs', [entry[0] for entry in entries])
            outcome = {}
            for segment, recheck, _, _ in entries:
                try:
                    outcome[segment] = recheck(tx, checked), None
                except RetainedCapture:
                    outcome[segment] = False, 'retained_without_transcription'
                except BatchPrivacyBlocked:
                    outcome[segment] = False, 'privacy_blocked'
            return outcome

        try:
            outcome = await stage('recheck_batch', read_only, recheck_batch, deadline=deadline)
        except Exception as error:
            # A shared read failure withholds every pending allow; never a durable decision.
            for segment, *_ in entries:
                retries[segment] = 30
            logger.warning(
                'event=batch_compute_admission_unevaluated exception_class=%s reason=other',
                bounded_exception_class(error),
            )
            return
        for segment, _, idle, observed in entries:
            approved, reason = outcome[segment]
            if reason:
                held_reason[segment] = reason
            settle(segment, approved, idle, observed)

    # Workers send four. Bound older callers too, and leave stores without
    # snapshot support on their original read -> policy -> seal sequence.
    width = _ADMISSION_WIDTH if read_only is not None else 1
    for start in range(0, len(leases), width):
        if time.monotonic() >= deadline:
            break
        await evaluate_batch(leases[start : start + width])

    # Finish every authorization before spending any remaining budget on telemetry.
    # An observation cannot make another unit miss its policy/transaction deadline.
    from utils.stt.allowance_session import Operation

    async def observe(uid, segment, seconds, period):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        scope = Operation(uid, 'batch_gpu', operation=f'batch-unit:{segment}', seconds=seconds, billing_period=period)
        await scope.reserve_async('parakeet', timeout=min(0.1, remaining))

    for start in range(0, len(observations), _ADMISSION_WIDTH):
        await asyncio.gather(*(observe(*row) for row in observations[start : start + _ADMISSION_WIDTH]))
    order = {lease['segment_id']: index for index, lease in enumerate(leases)}
    allowed.sort(key=order.__getitem__)
    result = {'allowed': allowed, 'retry_after': retries, 'held_reason': held_reason}
    if vocabularies is not None and allowed:
        owners = [owner_of[segment] for segment in allowed if segment in owner_of]
        # Always present on opt-in, even empty: its absence tells the worker the server cannot send any.
        result['vocabularies'] = await vocabularies.lookup(owners, budget=deadline - time.monotonic())
    return result
