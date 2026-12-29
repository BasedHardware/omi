"""Settle existing native Go recording receipts and fence Python handback.

Only a terminal receipt releases an ambiguous upload. A missing receipt
cannot establish that workerd never received the recording.
"""

from datetime import datetime, timezone
import logging
import math
import time

from prometheus_client import Counter

from config.go_batch import (
    declared_server_batch_native_record_enabled,
    native_record_cohort_contains,
    native_record_owner_listed,
)
from database import record_pause_custody as custody
from database import batch_pipeline_backfill_usage as backfill_usage, llm_usage, monthly_usage_totals
from database.batch_pipeline_projection_usage import charge_chain, commit_usage, extend_chain
from database.sync_content_documents import sync_content_document
from utils.batch_pipeline import go_session, speech_steps
from utils.batch_pipeline.contracts import ProjectionBinding
from utils.batch_pipeline.go_transport import GoAdmissionUnavailable
from utils.executors import batch_serving_executor, db_executor, run_blocking

logger = logging.getLogger(__name__)

KIND = 'native_record'
# The pending obligation's marker. The ledger fence is the authority; the marker
# only says this row needs a Go status poll even after the allowlist changes.
MARKER = 'go_native_record'
POLL_SECONDS = 600
STALL_SECONDS = 3600
# One request (go_session.MAX_ADMISSION_BYTES) holds about an hour of PCM16; half
# of that keeps a whole recording in one request and far from the transcript
# size that forces a rollover, for which workerd has no durable handback yet.
MAX_ROUTE_SECONDS = 1800
# The claim stores submit_lease_until, minted from the clock at claim time. The
# owning drain sends no byte after submit_lease_until - SUBMIT_HANDOFF_MARGIN_SECONDS
# (checked before the request opens and before every body slice), so however
# long audio preparation or a pause took, the last byte leaves at least the
# margin before another drain may read "absent" on a submitting fence as terminal.
SUBMIT_LEASE_SECONDS = 600
SUBMIT_HANDOFF_MARGIN_SECONDS = 300
SAMPLE_RATE = 16000
# resume() found the fence terminal; route() may replace exactly that fence.
REROUTE = 'go_reroute'
UNRESOLVED = 'unresolved'

OUTCOMES = (
    'accepted',
    'fallback_refused',
    'fallback_unavailable',
    'fence_lost',
    'python_owned',
    'ineligible',
    'pin_not_go',
    'transport_unconfigured',
    'audio_unavailable',
    'completed',
    'completed_partial',
    'handback_absent',
    'handback_failed',
    'pending',
    'stalled',
    'held_reseal',
    'held_in_flight',
    'held_retained',
    'held_live_fence',
    'held_ambiguous',
    'held_unconfirmed',
)
ROUTES = Counter(
    'omi_batch_pipeline_go_native_record_total',
    'Native recordings routed to, held by, or handed back from the Go session log, by outcome',
    ['outcome'],
)
for _outcome in OUTCOMES:
    ROUTES.labels(_outcome)


# Keep the existing outcome series stable. Only fixed ineligibility reasons enter this counter.
_INELIGIBLE = Counter(
    'omi_batch_pipeline_go_native_record_ineligible_total', 'Native Record declines by first gate', ['reason']
)
_DECLINES = {
    reason: _INELIGIBLE.labels(reason)
    for reason in (
        'not_native',
        'partial',
        'discarded',
        'byok',
        'wal_present',
        'revision',
        'profile_distrust',
        'server_batch_only_declared',
        'server_batch_only_auto',
        'language',
        'units',
        'too_long',
        'external_route',
        'recording_policy',
        'claim_changed',
        'allowance',
        'other',
    )
}
_SKIPPED = Counter(
    'omi_batch_pipeline_go_native_record_skipped_total', 'Sealed Record attempts outside the native cohort', ['stage']
)
_CALLER_SKIP = _SKIPPED.labels('caller')
_RECHECK_SKIP = _SKIPPED.labels('recheck')

COMPLETIONS = Counter(
    'omi_batch_pipeline_go_native_record_completions_total',
    'Completed Go native Record settlements by capture mode and outcome',
    ['mode', 'outcome'],
)
for _mode in ('live', 'server_batch_declared'):
    for _comp_outcome in ('completed', 'completed_partial'):
        COMPLETIONS.labels(_mode, _comp_outcome)

ZERO_COMPLETION_ALARMS = Counter(
    'omi_batch_pipeline_go_native_record_zero_completion_alarms_total',
    'Warnings emitted when Go native Record sees attempts for 30 minutes with zero completions',
)
ZERO_COMPLETION_WINDOW_SECONDS = 1800
ZERO_COMPLETION_ALARM_INTERVAL_SECONDS = 600
_SERVING_EFFECT: dict[str, float | int | None] = {
    'first_attempt_at': None,
    'attempts': 0,
    'completions': 0,
    'last_alarm_at': None,
}


def reset_serving_effect():
    """Reset in-process zero-completion watchdog state (tests only)."""
    _SERVING_EFFECT.update(first_attempt_at=None, attempts=0, completions=0, last_alarm_at=None)


def observe_serving_effect(now: float, *, completed: bool = False) -> bool:
    """Emit a warning log and counter if attempts run >=30m with zero Go native Record completions."""
    if completed:
        _SERVING_EFFECT['completions'] = int(_SERVING_EFFECT['completions'] or 0) + 1
        return False
    first = _SERVING_EFFECT['first_attempt_at']
    if first is None:
        _SERVING_EFFECT['first_attempt_at'] = now
        first = now
    attempts = int(_SERVING_EFFECT['attempts'] or 0) + 1
    _SERVING_EFFECT['attempts'] = attempts
    if int(_SERVING_EFFECT['completions'] or 0) > 0:
        return False
    elapsed = now - float(first)
    last_alarm = _SERVING_EFFECT['last_alarm_at']
    if elapsed >= ZERO_COMPLETION_WINDOW_SECONDS and (
        last_alarm is None or now - float(last_alarm) >= ZERO_COMPLETION_ALARM_INTERVAL_SECONDS
    ):
        _SERVING_EFFECT['last_alarm_at'] = now
        _count(ZERO_COMPLETION_ALARMS)
        logger.warning(
            'event=go_native_record_zero_completions_alarm elapsed_seconds=%d attempts=%d',
            int(elapsed),
            attempts,
        )
        return True
    return False


def _count(counter):
    try:
        counter.inc()
    except Exception:
        pass  # Attribution cannot change custody or prevent admission.


def observe_caller_skip():
    _count(_CALLER_SKIP)


def _observe(outcome, content, reason='-'):
    ROUTES.labels(outcome).inc()
    if outcome == 'ineligible':
        _count(_DECLINES.get(reason, _DECLINES['other']))
    # A one-way record prefix only: never an owner, conversation or payload.
    logger.info('event=go_native_record outcome=%s reason=%s record=%s', outcome, reason, str(content or '-')[:16])


def observe_handback(state, content):
    _observe('handback_absent' if state is None else 'handback_failed', content)


def _fence_key(uid, content):
    return f'{uid}/{content}'


def go_owned(fence) -> bool:
    return fence.get('engine') == 'go' and fence.get('kind') == KIND


def in_flight(fence, now) -> bool:
    """The admission may still be on its way to workerd; "absent" is not terminal yet."""
    if fence.get('submit_state') != 'submitting':
        return False
    lease = fence.get('submit_lease_until')
    # A malformed lease fails closed: held and counted, never handed back.
    if isinstance(lease, bool) or not isinstance(lease, (int, float)):
        return True
    return now < lease


def ambiguous(fence) -> bool:
    """The admission's reply was ambiguous: workerd may still commit it, so "absent" is never terminal."""
    return fence.get('submit_state') == 'ambiguous'


def absence_terminal(fence) -> bool:
    """Only a session workerd accepted proves, by its absence, that nothing can publish.

    ``submitting`` (no reply recorded, at any lease age), ``ambiguous`` and any
    malformed state need workerd's own ``completed`` or ``failed``.
    """
    return fence.get('submit_state') == 'submitted'


def _same_fence(fence, handle, token) -> bool:
    return go_owned(fence) and fence.get('job_id') == handle and fence.get('claim_token') == token


def _hold(store, segment, handle, now):
    def body(tx):
        latest = tx.get('jobs', segment)
        if latest.get('state') != 'record_pending' or (latest.get(MARKER) or {}).get('handle') != handle:
            return
        latest['available_at'] = max(latest.get('available_at', 0), now + POLL_SECONDS)
        tx.put('jobs', segment, latest)

    store.run(body)


def _remember_reseal(store, uid, content, segment, fence, revision, now):
    """Index an unsubmitted seal on the pending job, separate from failed SQL chunks."""

    def body(tx):
        latest = tx.get('jobs', segment)
        marker = latest.get(MARKER) or {}
        if latest.get('state') != 'record_pending' or not _same_fence(
            fence, marker.get('handle'), marker.get('claim_token')
        ):
            return
        ledger = tx.get('content', _fence_key(uid, content))
        if not _same_fence(ledger, fence['job_id'], fence['claim_token']) or ledger.get('usage_committed_at') is None:
            return
        target = tx.get('conversations', f"{uid}/{latest['conversation_id']}")
        if target.get('record_upload_revision') != revision:
            return
        pointer = {'upload_revision': revision, 'claim_token': fence['claim_token']}
        existing = latest.get('native_record_reseal') or {}
        if all(existing.get(key) == value for key, value in pointer.items()):
            return
        latest['native_record_reseal'] = {**pointer, 'created_at': now}
        tx.put('jobs', segment, latest)

    store.run(body)


def lookup_candidate(job) -> bool:
    return (
        (job.get('record_snapshot') or {}).get('server_batch_only') is True
        and not job.get('partial_coordinator')
        and declared_server_batch_native_record_enabled()
    )


def prepare_drain_marker(tx, job, lookup):
    """Use the existing drain lease to index first submissions, even across rollback.

    A lookup marker confers no authority. Materialize the full marker from the
    durable ledger on the next lease before settlement, including after a crash.
    """
    marker = job.get(MARKER)
    if marker == {'lookup': True}:
        fence = tx.get('content', _fence_key(job['owner_id'], job['record_content_id']))
        if go_owned(fence):
            if custody.exposed(fence):
                job[custody.EXPOSED] = True
            job[MARKER] = {
                'handle': fence['job_id'],
                **{
                    k: fence[k]
                    for k in (
                        'claim_token',
                        'engine_epoch',
                        'upload_revision',
                        'routed_at',
                        'server_batch_only',
                        'byok',
                    )
                    if k in fence
                },
            }
            return
        job.pop(MARKER)
    if lookup and MARKER not in job:
        job[MARKER] = {'lookup': True}


def _handback(store, uid, content, segment, handle, token, now, *, owner=False, observed=None):
    """Return custody to Python only for the exact Go fence that holds nothing publishable.

    ``retained`` keeps a previous debit with its Go recovery obligation.
    ``handed_back`` releases to Python; ``held`` awaits proof; ``lost`` when
    another claim replaced it. ``owner`` is only for ``route()``'s submit path:
    the owning drain's own refusal or no-byte evidence for its still-
    ``submitting`` request. Any other caller hands back on workerd's own
    ``failed`` (``observed``) once nothing is in flight, or on absence only
    for a ``submitted`` fence.
    """

    def body(tx):
        fence = tx.get('content', _fence_key(uid, content))
        if not _same_fence(fence, handle, token):
            return 'lost'
        if owner:
            if fence.get('submit_state') != 'submitting':
                return 'held'
        elif in_flight(fence, now) or (observed != 'failed' and not absence_terminal(fence)):
            return 'held'
        latest = tx.get('jobs', segment)
        if fence.get('usage_committed_at') is not None:
            # A usage-only ledger blocks Python admission forever. Keep Go custody
            # and the original charge chain, including after a pre-admission refusal.
            marker = latest.get(MARKER) or {}
            if (
                latest.get('state') != 'record_pending'
                or marker.get('handle') != handle
                or marker.get('claim_token') != token
            ):
                return 'lost'
            if observed == 'failed':
                _record_handback(latest, marker, now)
            else:
                latest['native_record_reseal'] = {
                    'upload_revision': fence['upload_revision'],
                    'claim_token': token,
                    'created_at': now,
                }
                fence['submit_state'] = 'retry'
                tx.put('content', _fence_key(uid, content), fence)
            latest['available_at'] = max(latest.get('available_at', 0), now + POLL_SECONDS)
            tx.put('jobs', segment, latest)
            return 'retained'
        tx.put('content', _fence_key(uid, content), {})
        if latest.get(MARKER) == {'lookup': True}:
            # The hint can remain until the reservation is consumed. A refusal
            # must still clear the ledger immediately, before Python staging.
            tx.check_privacy(uid, (latest['conversation_id'],), latest['privacy_generation'])
        elif MARKER in latest:
            latest.pop(MARKER)
            tx.put('jobs', segment, latest)
        return 'handed_back'

    return store.run(body)


def _record_handback(job, marker, now):
    # The operator resolves only failed, undeleted chunks via native_record_handback.sql.
    # Store the pointer outside MARKER so a later claim cannot replace it.
    job['native_record_handback_pending'] = True
    job.setdefault('native_record_handbacks', {}).setdefault(
        marker['handle'], {'upload_revision': marker['upload_revision'], 'created_at': now}
    )


def _close(store, segment, handle, token, status, now, resealing, current):
    def body(tx):
        latest = tx.get('jobs', segment)
        marker = latest.get(MARKER) or {}
        if (
            latest.get('state') != 'record_pending'
            or marker.get('handle') != handle
            or marker.get('claim_token') != token
        ):
            return False, None
        if status.get('status') == 'partial_failure' or status.get('failed_segments'):
            if resealing and handle in latest.get('native_record_handbacks', {}):
                return True, None
            _record_handback(latest, marker, now)
        if resealing:
            # The next seal still needs this reservation.
            tx.put('jobs', segment, latest)
            return True, None
        latest.update(
            state='committed',
            merge_pending=False,
            completed_at=now,
            **{MARKER: {**marker, 'completed_at': now, 'failed_segments': status.get('failed_segments', 0)}},
        )
        outcome = custody.stamp(latest, current, 'go_claimed')
        tx.put('jobs', segment, latest)
        return True, outcome

    closed, outcome = store.run(body)
    custody.finalized(outcome)
    return closed


async def _read_fence(store, uid, content):
    return await run_blocking(db_executor, store.run, lambda tx: tx.get('content', _fence_key(uid, content)))


async def _status(uid, handle):
    try:
        reply = await run_blocking(batch_serving_executor(), go_session.status, uid, handle)
    except GoAdmissionUnavailable:
        return 'unavailable', {}
    return (None if reply is None else reply.get('status')), (reply or {})


def _valid_declared_speech_seconds(status) -> float | None:
    seconds = status.get('speech_seconds')
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or not 0 <= seconds <= MAX_ROUTE_SECONDS * 128:
        return None
    return float(seconds)


_PRESERVED_USAGE_FIELDS = (
    'usage_committed_at',
    'usage_committed_seconds',
    'usage_steps',
    'usage_step_times',
    'allowance_billed_seconds',
    'allowance_billing_started_at',
)


def _settle_declared_usage(store, uid, content, handle, token, speech_seconds, now):
    """Commit paid-once usage for a declared server_batch_only Go native Record completion.

    Reseals carry prior committed usage on the content ledger and bill only any
    incremental whole-second speech delta above ``usage_committed_seconds``.
    """
    client = getattr(store, 'client', None) or getattr(getattr(store, 'store', None), 'client', None)
    if client is not None and hasattr(client, 'transaction'):
        ledger_ref = sync_content_document(client, uid, content)
        binding = ProjectionBinding(uid, handle, content, (content,), record_origin=True, native_record=True)
        stamp = datetime.fromtimestamp(now, timezone.utc)
        hour_key = stamp.strftime('%Y-%m-%d-%H')
        plan = llm_usage.resolve_usage_plan_id(uid, firestore_client=client) if int(speech_seconds) else None

        def debit(tx):
            ledger = ledger_ref.get(transaction=tx).to_dict() or {}
            if not _same_fence(ledger, handle, token):
                raise RuntimeError('declared native record fence changed')
            if ledger.get('usage_committed_at') is None:
                accounting = {
                    'hour': hour_key,
                    'updates': (
                        backfill_usage.usage_updates(stamp, int(speech_seconds), plan, source='record_batch')
                        if int(speech_seconds)
                        else {}
                    ),
                }
                commit_usage(
                    client,
                    tx,
                    ledger_ref,
                    ledger,
                    binding,
                    accounting,
                    speech_seconds,
                    now,
                    monthly_usage_totals.queue_increment,
                )
                return ([0.0, speech_seconds], [now]) if speech_seconds > 0 else ([0.0], [])
            prior_seconds = float(ledger.get('usage_committed_seconds') or 0.0)
            if speech_seconds <= prior_seconds:
                return charge_chain(ledger)
            delta = max(0, int(speech_seconds) - int(prior_seconds))
            updates = backfill_usage.usage_updates(stamp, delta, plan, source='record_batch') if delta > 0 else {}
            if updates:
                owner_ref = client.collection('users').document(uid)
                tx.set(owner_ref.collection('hourly_usage').document(hour_key), updates, merge=True)
                monthly_usage_totals.queue_increment(tx, owner_ref, datetime.strptime(hour_key, '%Y-%m-%d-%H'), updates)
            steps, times = extend_chain(*charge_chain(ledger), speech_seconds, now)
            previous_billed = ledger.get('allowance_billed_seconds')
            billed = (
                previous_billed + delta
                if type(previous_billed) is int and 0 <= previous_billed <= int(prior_seconds)
                else None
            )
            tx.update(
                ledger_ref,
                {
                    'usage_committed_at': stamp,
                    'usage_committed_seconds': speech_seconds,
                    'usage_steps': steps,
                    'usage_step_times': times,
                    'allowance_billed_seconds': billed,
                },
            )
            return steps, times

        steps, times = backfill_usage.publish(client, uid, debit)
        speech_steps.record_speech_steps(binding, 'record_batch', steps, times, now)
        return True

    def body(tx):
        fence = tx.get('content', _fence_key(uid, content))
        if not _same_fence(fence, handle, token):
            return False
        prior_seconds = float(fence.get('usage_committed_seconds') or 0.0)
        if fence.get('usage_committed_at') is None or speech_seconds > prior_seconds:
            fence['usage_committed_at'] = datetime.fromtimestamp(now, timezone.utc)
            fence['usage_committed_seconds'] = max(prior_seconds, speech_seconds)
            tx.put('content', _fence_key(uid, content), fence)
        return True

    return store.run(body)


async def _settle(store, uid, content, segment, fence, now, current, *, prior_status=None, atomic_handback=False):
    """Poll one Go-owned session. None hands the recording back to Python in this pass."""
    handle, token = fence.get('job_id'), fence.get('claim_token')
    state, status = (prior_status['status'], prior_status) if prior_status is not None else await _status(uid, handle)

    async def held(outcome, reason):
        await run_blocking(db_executor, _hold, store, segment, handle, now)
        _observe('stalled' if _stalled(fence, now) else outcome, content, reason)
        return {'outcome': 'go_held'}

    if state is None and not absence_terminal(fence) and not in_flight(fence, now):
        # No accepted reply is recorded: workerd may still commit it, so absent proves nothing, at any age.
        return await held('held_ambiguous' if ambiguous(fence) else 'held_unconfirmed', 'absent')
    if state is None or state == 'failed':
        if in_flight(fence, now):
            # The claim's request may not have reached workerd yet: absent proves nothing.
            await run_blocking(db_executor, _hold, store, segment, handle, now)
            _observe('held_in_flight', content, 'absent' if state is None else 'failed')
            return {'outcome': 'go_held'}
        if atomic_handback and absence_terminal(fence) and fence.get('usage_committed_at') is None:
            # Keep the accepted receipt until Python commits. If staging fails or the
            # drain dies, the next drain can still re-poll this exact submission.
            return {'outcome': 'go_handback', 'fence': fence, 'observed': state}
        result = await run_blocking(
            db_executor, _handback, store, uid, content, segment, handle, token, now, observed=state
        )
        if result == 'handed_back':
            observe_handback(state, content)
            return None
        if result == 'retained':
            _observe('held_reseal', content, state or 'absent')
            return {'outcome': 'go_held'}
        if result == 'held':
            # The fence changed after this drain read it (for example, the owner recorded a reply).
            return await held('held_unconfirmed', 'absent' if state is None else 'failed')
        _observe('fence_lost', content)
        return {'outcome': 'go_fence_lost'}
    if state in ('completed', 'partial_failure'):
        declared_server_batch = fence.get('server_batch_only') is True
        speech_seconds = _valid_declared_speech_seconds(status)
        if declared_server_batch and not fence.get('byok'):
            if speech_seconds is None:
                return await held('held_unconfirmed', 'declared_speech_seconds_missing')
            settled = await run_blocking(
                db_executor, _settle_declared_usage, store, uid, content, handle, token, speech_seconds, now
            )
            if not settled:
                _observe('fence_lost', content)
                return {'outcome': 'go_fence_lost'}
        if prior_status is not None and state == 'completed' and not status.get('failed_segments'):
            # The new revision still needs the reservation, even during rollback.
            return {'outcome': REROUTE}
        closed = await run_blocking(
            db_executor, _close, store, segment, handle, token, status, now, prior_status is not None, current
        )
        if prior_status is not None:
            return {'outcome': REROUTE if closed else 'go_fence_lost'}
        if closed:
            outcome = (
                'completed_partial' if (state == 'partial_failure' or status.get('failed_segments')) else 'completed'
            )
            mode = 'server_batch_declared' if declared_server_batch else 'live'
            _observe(outcome, content)
            _count(COMPLETIONS.labels(mode, outcome))
            observe_serving_effect(now, completed=True)
            logger.info(
                'event=go_native_record_completion mode=%s outcome=%s speech_seconds=%.3f failed_segments=%d record=%s',
                mode,
                outcome,
                speech_seconds or 0.0,
                int(status.get('failed_segments') or 0),
                str(content or '-')[:16],
            )
        return {'outcome': 'go_completed', 'job_id': handle}
    await run_blocking(db_executor, _hold, store, segment, handle, now)
    _observe('stalled' if _stalled(fence, now) else 'pending', content, state)
    return {'outcome': 'go_pending', 'job_id': handle}


def _stalled(fence, now) -> bool:
    routed_at = fence.get('routed_at')
    return isinstance(routed_at, (int, float)) and now - routed_at > STALL_SECONDS


async def _terminal(uid, fence, now):
    """Return terminal proof and the status needed to settle a prior seal."""
    if fence.get('submit_state') == 'retry':
        return True, {}
    if in_flight(fence, now):
        return False, {}
    state, status = await _status(uid, fence.get('job_id'))
    return state in ('completed', 'partial_failure', 'failed') or (state is None and absence_terminal(fence)), status


async def resume(store, pending, current, *, now=None, python_admission=False):
    """Settle a recording the Go lane already owns, before any Python listing or download.

    A go_handback result authorizes an exact-receipt comparison at Python admission.
    A changed seal remains Go-owned until the owner settles it.
    """
    uid = pending['owner_id']
    if not pending.get(MARKER) and not native_record_owner_listed(uid):
        return None
    now = time.time() if now is None else now
    content, segment = pending['record_content_id'], pending['segment_id']
    fence = await _read_fence(store, uid, content)
    if not go_owned(fence):
        return None
    if fence.get('submit_state') == 'retry' or fence.get('upload_revision') != current.get('record_upload_revision'):
        can_route = native_record_cohort_contains(uid, go_owns=True) and not current.get('record_audio_partial')
        declared = fence.get('server_batch_only') is True
        if declared and not declared_server_batch_native_record_enabled():
            can_route = False
        # Rollback blocks new claims, but must not discard an earlier seal's successful speech.
        if can_route or declared:
            terminal, prior = await _terminal(uid, fence, now)
            if terminal:
                if prior.get('status') == 'partial_failure' or (declared and prior.get('status') == 'completed'):
                    result = await _settle(store, uid, content, segment, fence, now, current, prior_status=prior)
                    if not result or result['outcome'] != REROUTE:
                        return result
                if declared and not fence.get('byok'):
                    await run_blocking(
                        db_executor,
                        _remember_reseal,
                        store,
                        uid,
                        content,
                        segment,
                        fence,
                        current.get('record_upload_revision'),
                        now,
                    )
        reason = 'prior_live' if can_route else 'route_off'
        await run_blocking(db_executor, _hold, store, segment, fence.get('job_id'), now)
        _observe('held_reseal', content, reason)
        return {'outcome': 'go_held'}
    atomic_handback = (
        python_admission
        and fence.get('server_batch_only') is True
        and not declared_server_batch_native_record_enabled()
        and not current.get('record_audio_partial')
        and not pending.get('partial_coordinator')
    )
    return await _settle(store, uid, content, segment, fence, now, current, atomic_handback=atomic_handback)
