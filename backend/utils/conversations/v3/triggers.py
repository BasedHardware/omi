"""Lightweight capture outbox and named-task trigger; no model or builder imports."""

import hashlib
import logging
import math
import os
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from google.api_core.exceptions import NotFound

from config import reliability_experiments
from config.conversations_v3 import (
    SPEECH_LANDED_FIELD,
    conversations_v3_enabled,
    late_cadence_relax_enabled,
    late_follow_up_presence_read_enabled,
    late_follow_up_minute_name_enabled,
    late_follow_up_presence_skip_enabled,
    settle_older_enabled,
    v3_intake_held_out,
    wake_coalesce_cohort,
)
from database import conversations_v3 as store
from database.helpers import set_data_protection_level
from utils.cloud_tasks import enqueue_named_task
from utils.conversations.v3 import card_trace, finish_landing, handoff, hidden_wait, metrics, wake_attribution
from utils.observability.fallback import record_fallback
from utils.stt.demand_presence import owner_presence

logger = logging.getLogger(__name__)

# Reliability experiment instant_live_text: a refused wake is followed up at the end of a slot this long.
FOLLOW_UP_SLOT_SECONDS = 15
# Margin 50 W2D (CONVERSATIONS_V3_LATE_CADENCE_RELAX): the slot while every live session of the owner hides the
# transcript. Aligned to the minute, so a minute of continuous hidden speech shares one follow-up instead of four.
RELAXED_FOLLOW_UP_SLOT_SECONDS = 60

# SCA-6050 Phase 1 (C1, CONVERSATIONS_V3_WAKE_COALESCE). A write to a recording that has been owed for longer
# than one wake period (its stored v3_pending_since is this far behind) already had a wake due. Its wake is named
# by that epoch and a slot of this many seconds instead of by the minute: one task per owed epoch per slot, where
# every minute of writes added another before. A new epoch (a pass cleared or re-armed the marker) and every new
# slot get a fresh name, so a wake that was lost, refused by a finished same-minute name, or answered busy is
# replaced within one slot of the next write; the */5 sweep re-wakes anything owed for ten minutes without one.
# A refused owed name keeps the instant_live_text follow-up (C4 decides it like a refused minute name): the
# owed task may already have run, and the next slot is only reached by another write.
OWED_AFTER = timedelta(seconds=90)
OWED_SLOT_SECONDS = 300
# Producers whose wake is coalesced while the work is owed. An End, a native ready, a held Finish's landing
# and every builder continuation are never coalesced.
OWED_COALESCE_SOURCES = frozenset({'speech_write', 'batch_commit', 'sync_assign'})
# A paged pass's continuation (C3) has its own name shape, so an earlier plain-minute task cannot swallow it, and
# passes asking for the same wake share it instead of one task per lease token: ``-<minute>-unvisited`` (always a
# minute ahead of the pass that asks), ``-backoff-<second>`` (the backoff's expiry plus 5 s; a later expiry is a
# later second, so a backoff extended under a waiting or running wake always gets a fresh wake after it ends).
COALESCED_CONTINUATIONS = frozenset({'unvisited', 'backoff'})
RECONCILE_PATH = '/v1/conversations-v3/reconcile'
MEMORY_PATH = '/v1/conversations-v3/memory'
# A stage task is named by the work it does (conversation and content state), so the same hand-off made
# again, by every pass that finds the work still owed while its task waits in a backlog, is refused as a
# duplicate. Cloud Tasks also remembers a finished name for about an hour; the clock slot in the name
# makes the bound on work that is owed again in the same state explicit instead of resting on that.
STAGE_NAME_SLOT_SECONDS = 3600


def mark_new(uid, row, *, continuation=False):
    """``continuation``: a v3 rotation successor of a recording row, the same capture, not new intake."""
    if (
        getattr(row.get('source'), 'value', row.get('source')) in {'omi', 'phone'}
        and not row.get('imported')
        and not row.get('v3_derived')
        and row.get('data_protection_level') != 'private'
        and conversations_v3_enabled(uid)
        # Holdout (SCA-2918): a held-out owner's new rows stay legacy; stored v3 rows keep draining,
        # and so does a capture in flight, whose rotation successor stays v3.
        and (continuation or not v3_intake_held_out(uid))
    ):
        _mark_resolved(uid, row)


def committed_sync_assignment(uid, assigned, *, attempts=3):
    """Wake reconcile for a recording a batch projection created or appended to. Post-commit, never raises.

    The assignment and its receipt are durable, so a failure must not replay the unit. A created
    recording is already stored v3_pending (``mark_new``) and the sweep finds it. An append owes its
    reconcile only through ``changed``'s ``mark_pending``, so that write is retried; if every attempt
    fails the append waits for the owner's next change, and the degraded branch is counted.
    """
    if not assigned.get('recording'):
        return
    # The record replacement bumps this revision in the transaction that lands
    # its speech. Later units still get the ordinary wake.
    landed_at = assigned.get(SPEECH_LANDED_FIELD)
    batch_landed_at = (
        landed_at if assigned.get('record_projection_revision') == 1 and isinstance(landed_at, datetime) else None
    )
    failure = 'none'
    for attempt in range(attempts):
        try:
            changed(uid, assigned['id'], source='batch_commit', batch_landed_at=batch_landed_at)
            return
        except Exception as error:
            failure = type(error).__name__
            if attempt + 1 < attempts:
                time.sleep(0.2 * (2**attempt))
    logger.error('event=batch_projection action=v3_wake outcome=error exception_type=%s', failure)
    record_fallback(
        component='other', from_mode='dispatch', to_mode='none', reason='enqueue_failed', outcome='degraded'
    )


@set_data_protection_level(data_arg_name='row')
def _mark_resolved(uid, row):
    if row.get('data_protection_level') != 'private':
        row.update(
            recording=True,
            terminal_no_derived_effects=True,
            v3_pending=True,
            v3_pending_since=datetime.now(timezone.utc),
            **{SPEECH_LANDED_FIELD: datetime.now(timezone.utc)},
            structured={},
        )


def task_base():
    base = os.getenv('CONVERSATIONS_V3_TASKS_URL', '').rstrip('/')
    if not base:
        target = urlsplit(os.getenv('SYNC_TASKS_HANDLER_URL', ''))
        base = target.scheme + '://' + target.netloc if target.scheme and target.netloc else ''
    if not base:
        raise RuntimeError('conversations_v3_task_target_unconfigured')
    return base


def queue(kind=None):
    """The builder queue, or the queue of a stage (``handoff.SUMMARY``, ``handoff.MEMORY``) or of the
    ``handoff.USER`` lane: the builder queue's name plus that suffix."""
    base = os.getenv('CONVERSATIONS_V3_TASKS_QUEUE', 'conversations-v3')
    return base + handoff.SUFFIXES[kind] if kind else base


def enqueue(
    uid,
    *,
    source,
    at=None,
    manual_end_id=None,
    native_manual_ready=None,
    native_rearm=False,
    wake_key=None,
    settlement=False,
    finish_wake=None,
    owed_since=None,
    c1_cohort=None,
    continuation=None,
    outline_open_id=None,
    hidden_deadline=False,
):
    """``source`` names the call site that asks for the wake (``wake_attribution.WAKE_SOURCES``). Each
    create attempt is counted once in ``omi_conversations_v3_wakes_total``; it changes nothing else.

    ``owed_since`` (C1): the owed epoch of a write to already-owed work, named ``-owed-<epoch>-<slot>``.
    ``continuation`` (C3): ``'unvisited'`` (``-<minute>-unvisited``) or ``'backoff'`` (``-backoff-<second>``).
    ``hidden_deadline`` (``hidden_wait``): ``-hidden-<second>``. A revision that predates the field runs a full pass."""
    if settlement and not settle_older_enabled(uid):
        return  # #26771 is off for this owner: no settlement wake is dispatched, as on main
    # A fractional silence deadline must have elapsed when reconcile runs.
    # Truncating can wake it early and defer a finished group for another minute.
    scheduled = math.ceil(at.timestamp()) if at is not None else int(datetime.now(timezone.utc).timestamp())
    minute = scheduled // 60
    prefix = 'conversations-v3-' + hashlib.sha256(uid.encode()).hexdigest()[:32]
    task_id = f'{prefix}-{minute}'
    # Preserve the producer's assignment across retries and percentage changes. A refused
    # wake's slot-end task measures from the same write, including time spent waiting for the slot.
    attribution = {'c1_cohort': c1_cohort, 'c1_wake_ms': time.time_ns() // 1_000_000} if c1_cohort else {}
    payload = {'uid': uid, **attribution, **card_trace.wake_clock(uid, scheduled)}
    if finish_wake is not None:
        cut_key, landed_at = finish_wake
        # Name by cut across minutes. Re-arming a stale hold, repeated projection or a lost queue
        # acknowledgement cannot buy another successful dispatch for the same End.
        cut = hashlib.sha256(cut_key.encode()).hexdigest()[:32]
        task_id = f'{prefix}-finish-landed-{cut}'
        payload['finish_landed_at'] = landed_at.isoformat()
    elif native_manual_ready is not None:
        cid, upload_revision = native_manual_ready
        recording_key = hashlib.sha256(cid.encode()).hexdigest()[:32]
        wake = 'native-rearm' if native_rearm else 'native-ready'
        task_id = f'{prefix}-{wake}-{recording_key}-{upload_revision}'
        payload['trigger'] = 'native_manual_ready'
    elif manual_end_id:
        # A live task may already have completed in this minute. Its retained
        # Cloud Tasks name must not swallow the user's later explicit close.
        task_id += '-end-' + hashlib.sha256(manual_end_id.encode()).hexdigest()[:32]
    elif settlement:
        # A normal wake in this minute can run before the deadline. Coalesce settlement wakes
        # only at the same delivery second, including across repeated builder passes.
        task_id = f'{prefix}-settle-{scheduled}'
        payload['trigger'] = 'settlement_deadline'
    elif hidden_deadline:
        task_id = f'{prefix}-hidden-{scheduled}'
        payload['hidden_deadline'] = True
    elif owed_since is not None:
        task_id = f'{prefix}-owed-{int(owed_since.timestamp())}-{scheduled // OWED_SLOT_SECONDS}'
    elif continuation is not None:
        if continuation not in COALESCED_CONTINUATIONS:
            raise ValueError('unknown_continuation')
        task_id = f'{prefix}-{minute}-unvisited' if continuation == 'unvisited' else f'{prefix}-backoff-{scheduled}'
    if outline_open_id is not None:
        # A completed fallback has no pending recording marker. Keep the explicit open's target on retry.
        payload.update(stage='outline_open', cid=outline_open_id)
        wake_key = f'outline-open:{outline_open_id}'
    if wake_key:
        # A builder continuation: an earlier same-minute wake may run (busy) under this pass's lease.
        task_id += '-wake-' + hashlib.sha256(wake_key.encode()).hexdigest()[:32]
    try:
        base = task_base()
        builder_queue = queue()
        url = base + RECONCILE_PATH
        created = None
        # A user's End travels on its own queue (handoff.py); the task groups the account and writes that
        # conversation's summary back to back. If that queue refuses the task, the wake goes out as before.
        lane = handoff.wake_lane(
            uid, user_end=bool(manual_end_id) or native_manual_ready is not None or finish_wake is not None
        )
        if lane == handoff.USER:
            try:
                created = enqueue_named_task(
                    queue(handoff.USER), url, task_id, {**payload, 'lane': lane}, schedule_at=scheduled
                )
            except Exception as error:
                handoff.fell_back('user_wake', error)
                lane = handoff.BACKGROUND
        if lane != handoff.USER:
            created = enqueue_named_task(builder_queue, url, task_id, payload, schedule_at=scheduled)
    except Exception:
        # One logical create: a user-lane refusal that fell back to the builder queue is counted once.
        wake_attribution.wake(source, 'error')
        raise
    # A refused owed name (C1) is the write joining its epoch's task for this slot: ``coalesced``, not ``deduped``.
    wake_attribution.wake(source, 'created' if created else 'coalesced' if owed_since is not None else 'deduped')
    slot_end = (scheduled // FOLLOW_UP_SLOT_SECONDS + 1) * FOLLOW_UP_SLOT_SECONDS
    if (
        created is False
        and at is None
        and not manual_end_id
        and native_manual_ready is None
        and not settlement
        and not wake_key
        and finish_wake is None
        and continuation is None
        and reliability_experiments.enabled('instant_live_text', uid)
    ):
        # Experiment instant_live_text: this minute's name is taken. Its task may have read the owner's
        # speech before this write (it ran or is running) or may be scheduled for later in the minute,
        # so the write would wait for the owner's next scheduled wake. One task at the end of the
        # current slot starts after every write of that slot; further writes of the slot share its name.
        # Even an undispatched task due now can hit a busy owner and be ACKed without reading this
        # write. Keep the slot wake independent of the original task's schedule (SCA-10135).
        # Only write-driven wakes do this, an owed write's (C1) included: the builder's own scheduled wakes (at=)
        # never chain.
        # SCA-6050: count whether anyone could see the text (the owner's listen presence). Measurement only
        # unless suppression is switched on; any doubt (no session, stale, unread, error) is not hidden.
        follow_up_at = slot_end
        follow_up_id = None
        if not late_follow_up_presence_read_enabled():
            wake_attribution.presence('disabled')
        else:
            seen = owner_presence(uid)
            if seen == 'hidden' and late_follow_up_presence_skip_enabled():
                # The write is already marked pending; it is grouped at the owner's next wake, as with the
                # experiment off.
                wake_attribution.presence('skipped')
                return created
            wake_attribution.presence('would_skip' if seen == 'hidden' else seen)
            if seen == 'hidden' and late_cadence_relax_enabled():
                # Margin 50 W2D: nobody sees this text sooner, so the follow-up waits for the minute's end. Still
                # one follow-up for the write, so its speech is grouped within a minute; an End, a Finish and a
                # native ready keep their own immediate wakes above.
                follow_up_at = (scheduled // RELAXED_FOLLOW_UP_SLOT_SECONDS + 1) * RELAXED_FOLLOW_UP_SLOT_SECONDS
                if late_follow_up_minute_name_enabled():
                    # SCA-6050: due at the next minute's first second, so it takes that minute's ordinary name.
                    # The next minute's first write is refused by it (and follows up as any refused write) instead
                    # of creating a second pass a second later; a task already holding the name (a write or a
                    # builder wake due in that minute) absorbs this write instead.
                    follow_up_id = f'{prefix}-{follow_up_at // 60}'
        try:
            late = enqueue_named_task(
                builder_queue,
                url,
                follow_up_id or f'{task_id}-late-{follow_up_at}',
                {'uid': uid, **attribution, **card_trace.wake_clock(uid, follow_up_at)},
                schedule_at=follow_up_at,
            )
        except Exception:
            wake_attribution.wake('late_follow_up', 'error')
            raise
        # Its own create attempt, attributed to the follow-up rather than to the wake that was refused.
        wake_attribution.wake('late_follow_up', 'created' if late else 'deduped')
        if late:
            logger.info('event=v3_wake action=late_follow_up outcome=enqueued')

    return created


def _stage_task_id(stage, uid, cid, stamp, *, slot_seconds=STAGE_NAME_SLOT_SECONDS):
    slot = int(datetime.now(timezone.utc).timestamp()) // slot_seconds
    owner = hashlib.sha256(uid.encode()).hexdigest()[:32]
    conversation = hashlib.sha256(cid.encode()).hexdigest()[:16]
    return f'conversations-v3-{stage}-{owner}-{conversation}-{stamp}-{slot}'


def enqueue_summary(uid, row, *, source, user_ended=False):
    """One task that writes one conversation's owed summary. Raises when the task cannot be created.

    It reuses the reconcile route with extra payload fields. A revision that predates the split ignores
    them and runs a whole builder pass for the account, which writes the same summary. The queue is the
    hand-off's choice (``handoff.summary_queue``): the user queue for a conversation a user ended, so it
    does not wait behind automatic summaries when a background pass, not the End's own wake, found it
    owed; the lowest-priority queue for the rewrite of an automatic conversation's summary (``v3_rewrites``
    counts them on the row); the summary queue for a first summary. ``source`` attributes the create
    attempt like ``enqueue``'s.
    """
    retry_at = row.get('v3_process_retry_after')
    stamp = '-'.join(
        str(part)
        for part in (
            int(row.get('sync_content_revision') or 0),
            int(row.get('v3_process_attempts') or 0),
            int(retry_at.timestamp()) if isinstance(retry_at, datetime) else 0,
        )
    )
    try:
        created = enqueue_named_task(
            queue(handoff.summary_queue(user_ended=user_ended, rewrite=int(row.get('v3_rewrites') or 0) > 0)),
            task_base() + RECONCILE_PATH,
            _stage_task_id(handoff.SUMMARY, uid, row['id'], stamp),
            {'uid': uid, 'stage': handoff.SUMMARY, 'cid': row['id']},
            schedule_at=(
                math.ceil(retry_at.timestamp())
                if row.get('end_tail_rewrite') and isinstance(retry_at, datetime)
                else None
            ),
        )
    except Exception:
        wake_attribution.wake(source, 'error')
        raise
    wake_attribution.wake(source, 'created' if created else 'deduped')
    return created


CONTINUATION_DELAY_SECONDS = 3


def enqueue_continuation(uid, payload, *, queue_name, task_name, retry):
    """The same reconcile task again, scheduled ``CONTINUATION_DELAY_SECONDS`` ahead, for a delivery that
    settled a summary and then spent its pass budget. Without it the queue retries that delivery after its
    backoff (30 s or more), once per summary of a backlog; the short delay lets the current handler unwind
    before Cloud Tasks dispatches the next pass. Named by the delivery's task name and retry count: a
    second delivery of the same attempt is refused instead of starting another pass. True when this call
    created the task, False when the name was refused; raises when the task cannot be created."""
    if queue_name not in {queue(), *(queue(kind) for kind in handoff.SUFFIXES)}:
        raise ValueError('continuation_queue_unknown')
    if not task_name:
        raise ValueError('continuation_task_unnamed')
    owner = hashlib.sha256(uid.encode()).hexdigest()[:32]
    attempt = hashlib.sha256(f'{task_name}:{retry}'.encode()).hexdigest()[:32]
    schedule_at = math.ceil(time.time()) + CONTINUATION_DELAY_SECONDS
    try:
        created = enqueue_named_task(
            queue_name,
            task_base() + RECONCILE_PATH,
            f'conversations-v3-{owner}-continue-{attempt}',
            payload,
            schedule_at=schedule_at,
        )
    except Exception:
        wake_attribution.wake('budget_continuation', 'error')
        raise
    wake_attribution.wake('budget_continuation', 'created' if created else 'deduped')
    return created


def enqueue_memory(uid, *, retry_at=None, redrive=False):
    """Schedule one owner drain at the next owner-specific 15-second boundary.

    Every marker committed before a boundary is visible to that slot's task. A handoff after the
    boundary gets a fresh name even while the prior task is running. Builder retries and sweeps use
    distinct names so a retained task name from a normal dispatch cannot suppress recovery.
    """
    owner = hashlib.sha256(uid.encode()).hexdigest()[:32]
    window = 15
    offset = int(owner[:8], 16) % window
    earliest = max(datetime.now(timezone.utc), retry_at) if retry_at else datetime.now(timezone.utc)
    schedule_at = (math.floor((earliest.timestamp() - offset) / window) + 1) * window + offset
    mode = 'redrive' if redrive else 'retry' if retry_at else 'drain'
    task_id = f'conversations-v3-memory-{owner}-{mode}-{schedule_at}'
    url = task_base() + MEMORY_PATH
    payload = {'uid': uid}
    if redrive:
        try:
            created = enqueue_named_task(queue(handoff.MEMORY), url, task_id, payload, schedule_at=schedule_at)
        except NotFound:
            created = enqueue_named_task(queue(), url, task_id, payload, schedule_at=schedule_at)
            if created:
                record_fallback(
                    component='conversations_v3',
                    from_mode='stage_queue',
                    to_mode='builder_queue',
                    reason='enqueue_failed',
                    outcome='recovered',
                )
                metrics.safe_metric(lambda: metrics.MEMORY_EXTRACTIONS.labels('redrive_fallback').inc())
            return created
        if created:
            metrics.safe_metric(lambda: metrics.MEMORY_EXTRACTIONS.labels('redriven').inc())
        return created
    return enqueue_named_task(
        queue(handoff.MEMORY if retry_at is None else None),
        url,
        task_id,
        payload,
        schedule_at=schedule_at,
    )


def wake_native_manual_ready(uid: str, cid: str, upload_revision: int, *, rearm: bool = False) -> None:
    """Dispatch only after the existing v3 outbox marker commits."""
    try:
        enqueue(
            uid,
            source='native_ready',
            native_manual_ready=(cid, upload_revision),
            **({'native_rearm': True} if rearm else {}),
        )
    except Exception as error:
        metrics.RECONCILES.labels('dispatch_error').inc()
        logger.warning('v3 native manual dispatch deferred exception_type=%s', type(error).__name__)
        record_fallback(
            component='other', from_mode='dispatch', to_mode='sweeper', reason='enqueue_failed', outcome='degraded'
        )


def _wake_held_finish(uid, cid, landed_at):
    if not finish_landing.measuring():
        return False
    cut_key = finish_landing.landed(uid, cid, landed_at)
    if cut_key is None or not finish_landing.enabled(uid):
        return False
    try:
        created = enqueue(uid, source='finish_landed', finish_wake=(cut_key, landed_at))
    except Exception as error:
        finish_landing.record_error('dispatch_error', error)
        return False
    metrics.safe_metric(lambda: metrics.FINISH_LANDING_WAKES.labels('enqueued' if created else 'deduped').inc())
    if created:
        metrics.safe_metric(lambda: metrics.FINISH_LANDING_EXTRA_TASKS.labels('on').inc())
    return created


def _hidden_deadline_task(uid):
    return lambda at: enqueue(uid, source='hidden_silence', at=at, hidden_deadline=True)


def hidden_deadline_due(uid):
    return hidden_wait.due(uid, _hidden_deadline_task(uid))


def hold_hidden_group(uid, **group):
    return hidden_wait.group(uid, _hidden_deadline_task(uid), **group)


def hidden_requested(uid):
    """Someone asked to see speech that waits for a hidden owner's silence deadline: plan it at today's pace."""
    if not hidden_wait.pending_speech(uid):
        return
    try:
        if not enqueue(uid, source='hidden_request'):
            # This minute's task may have run before the speech; no later write is certain to wake the owner.
            enqueue(uid, source='hidden_request', at=datetime.now(timezone.utc) + timedelta(minutes=1))
    except Exception as error:
        logger.warning('event=v3_hidden_request outcome=enqueue_failed exception_type=%s', type(error).__name__)
        record_fallback(
            component='conversations_v3',
            from_mode='hidden_request',
            to_mode='silence_deadline',
            reason='enqueue_failed',
            outcome='degraded',
        )


def _hidden_waits(uid, cid, source, *, speech, capture_open):
    """Only a live capture's own writes wait. Batch, sync, repair, close and End wakes are never held."""
    if source == 'speech_write':
        return hidden_wait.write(uid, cid, _hidden_deadline_task(uid), speech=speech)
    return source == 'audio_rearm' and capture_open and hidden_wait.audio(uid, cid)


def changed(
    uid, cid, *, source, manual_end=False, batch_landed_at=None, wake_key=None, speech=True, capture_open=False
):
    """``speech`` False: the write changed no words. ``capture_open``: the recording is still capturing.
    ``wake_key`` names a wake that must not share this minute's task name with an earlier one.
    ``source`` attributes the wake (``enqueue``); a held End's own wake is ``finish_landed``."""
    eligible = source in OWED_COALESCE_SOURCES and not manual_end and not wake_key
    cohort = wake_coalesce_cohort(cid) if eligible else None
    owed = {} if cohort == 'on' else None
    if store.mark_pending(uid, cid, manual_end=manual_end, **({'owed': owed} if owed is not None else {})):
        if not manual_end and _hidden_waits(uid, cid, source, speech=speech, capture_open=capture_open):
            return
        owed_since = (owed or {}).get('since')
        if batch_landed_at is not None and _wake_held_finish(uid, cid, batch_landed_at):
            return
        enqueue_pending(
            uid,
            source=source,
            manual_end_id=cid if manual_end else None,
            **({'c1_cohort': cohort} if cohort else {}),
            **({'wake_key': wake_key} if wake_key else {}),
            **({'owed_since': owed_since} if _owed(owed_since) else {}),
        )


def _owed(since):
    """C1: the recording was already pending, and since a time one wake period ago or earlier. A stamp in the
    future is a builder's deferred wake (``preview_wakes``), not owed work: the write keeps its minute wake."""
    return since is not None and since <= datetime.now(timezone.utc) - OWED_AFTER  # a datetime (store.mark_pending)


def enqueue_pending(uid, *, source, manual_end_id=None, wake_key=None, owed_since=None, c1_cohort=None):
    try:
        enqueue(
            uid,
            source=source,
            **({'manual_end_id': manual_end_id} if manual_end_id else {}),
            **({'wake_key': wake_key} if wake_key else {}),
            **({'owed_since': owed_since} if owed_since is not None else {}),
            **({'c1_cohort': c1_cohort} if c1_cohort else {}),
        )
    except Exception as error:
        metrics.RECONCILES.labels('dispatch_error').inc()
        logger.warning('v3 dispatch deferred exception_type=%s', type(error).__name__)
        record_fallback(
            component='other', from_mode='dispatch', to_mode='sweeper', reason='enqueue_failed', outcome='degraded'
        )
