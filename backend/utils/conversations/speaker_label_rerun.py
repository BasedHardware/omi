"""One background labels-only speaker run after a resolver that ran out of time. Off by default.

A v3 summary or an End keeps the resolver at 45 s, so its notes keep their time. When that run stops on its time
limit without resolving, ``offer`` queues one named Cloud Task per conversation and transcript version on
backend-sync's sync-jobs queue. ``offer`` does only in-memory checks on the resolver's thread; the Redis count and
the enqueue run on ``speaker_label_offer_executor``. ``run`` reads the stored row after the pass persisted it and
resolves again with the full ceiling (``speaker_budget`` path ``labels``).

It writes only when the voices resolve, and only speaker fields, through the row-revision CAS of
``persist_speaker_resolution_if_current``: any write meanwhile (a rename, a new pass, a deletion) refuses it, and
the person's own names are applied on top. When an eligible, visible v3-derived conversation transitions from
owner-unknown to owner-known (and was not already armed or extracted for that resolved content), it atomically
arms ``v3_memory_pending`` in the same CAS transaction and wakes the v3 memory stage. No summary rewrite, tasks,
pushes, mail, webhooks or ``v3_created_pending``. No final pass (``final_pass_runner`` is a no-op) and no
owner-profile repair. Speaker evidence the resolver stores as a child document may be written by a run whose CAS
is then refused; it never changes the conversation row.

Cost is bounded per UTC day twice in Redis: queued runs at offer time and started runs (retries included).

``offer_past`` queues the same run for an owner's earlier conversations. It is built for later and not wired to
any schedule.
"""

import hashlib
import logging
import os
import re
import threading
import time
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping, Optional

from prometheus_client import Counter, Histogram

from config import speaker_label_rerun as config
from utils.conversations import speaker_budget
from utils.conversations.final_pass_split import derived_piece_ids
from utils.executor_marks import no_provider_call
from utils.executors import ExecutorSaturatedError, speaker_label_offer_executor, submit_with_context
from utils.observability import owner_recognition_diagnostics as owner_diagnostics
from utils.observability.fallback import record_fallback
from utils.observability.reasons import ReasonFamily, SpeakerLabelRerunOutcome, reason_label

logger = logging.getLogger(__name__)

# Imports inside functions are on purpose: speaker_resolution imports this module (the reverse import would
# cycle), and images that load the resolver without serving these runs (the batch worker) must not load Cloud
# Tasks, Redis or the conversations database through it.

KIND = 'speaker_label_rerun'
OUTCOMES = Counter(
    'omi_speaker_label_rerun_total', 'Background labels-only speaker runs by stage and outcome', ['stage', 'outcome']
)
RUN_SECONDS = Histogram(
    'omi_speaker_label_rerun_run_seconds',
    'Resolver time of one labels-only run',
    buckets=(5, 15, 30, 45, 60, 90, 120, 180, 300),
)
QUEUE_AGE_SECONDS = Histogram(
    'omi_speaker_label_rerun_queue_age_seconds',
    'From the planned start to the actual start of a labels-only run',
    buckets=(1, 10, 60, 300, 900, 3600, 4 * 3600, 24 * 3600),
)
# The paths whose timed-out resolver gets a rerun: a user's End and v3 summaries.
OFFER_PATHS = frozenset(('end', 'summary'))
# A run whose resolver ended within this of its limit ran out of time, even when no stop reason was recorded
# (a revalidation that failed at the deadline, for example).
TIMEOUT_MARGIN_SECONDS = 0.5
# The identity-only retry's own limit; its stored rows are never offered.
IDENTITY_RETRY_SECONDS = 5.0
ENQUEUE_TIMEOUT_SECONDS = 5.0
# Past runs start one a minute, so they never arrive at once and find the slots busy.
PAST_SPACING_SECONDS = 60
CHANNEL_SOURCES = ('desktop', 'phone', 'phone_call')
_SLOTS: Optional[threading.BoundedSemaphore] = None
_SLOTS_LOCK = threading.Lock()


def _count(stage: str, outcome: str) -> None:
    OUTCOMES.labels(
        stage=stage,
        outcome=reason_label(ReasonFamily.SPEAKER_LABEL_RERUN, outcome, SpeakerLabelRerunOutcome),
    ).inc()


def _membership(segments) -> str:
    from utils.conversations.speaker_resolution_inputs import transcript_membership

    return transcript_membership(segments)


def task_name(uid: str, conversation_id: str, membership: str) -> str:
    """Cloud Tasks refuses a second task with this name while the first is queued and for about an hour after."""
    digest = hashlib.sha256(f'{uid}\0{conversation_id}\0{membership}'.encode()).hexdigest()
    return f'slr-{digest[:48]}'


def _day_key(counter: str, now: float) -> str:
    return f'speaker-label-rerun:{counter}:' + datetime.fromtimestamp(now, timezone.utc).strftime('%Y%m%d')


def _take_daily_slot(counter: str, now: float) -> bool:
    """Counts ``offers`` or ``runs`` per UTC day in Redis; refuses past the cap. Raises on a Redis error."""
    from database.redis_db import create_bounded_redis_client

    key = _day_key(counter, now)
    with create_bounded_redis_client(0.5) as client:
        count = int(client.incr(key))
        if count == 1:
            client.expire(key, 2 * 86400)
    return count <= config.daily_cap()


def _return_daily_slot(counter: str, now: float) -> None:
    from database.redis_db import create_bounded_redis_client

    with create_bounded_redis_client(0.5) as client:
        client.decr(_day_key(counter, now))


def _binding() -> Optional[dict]:
    """backend-sync's own sync-jobs queue and handler (the 120 s ceiling is set there), never the enrichment route."""
    handler = os.getenv('SYNC_TASKS_HANDLER_URL', '').strip()
    binding = {
        'queue': os.getenv('SYNC_TASKS_QUEUE', '').strip(),
        'handler': handler,
        'audience': os.getenv('SYNC_TASKS_OIDC_AUDIENCE', '').strip() or handler,
        'invoker_sa': os.getenv('SYNC_TASKS_INVOKER_SA', '').strip(),
    }
    return binding if all(binding.values()) else None


def _enqueue(uid: str, conversation_id: str, membership: str, *, now: float, start_offset: int = 0) -> str:
    """Count, then enqueue. Fails closed: a Redis error raises before any task exists."""
    from utils.cloud_tasks import enqueue_named_task

    binding = _binding()
    if binding is None:
        return 'unconfigured'
    if not _take_daily_slot('offers', now):
        return 'capped'
    queued_at = int(now) + start_offset
    created = enqueue_named_task(
        binding['queue'],
        binding['handler'],
        task_name(uid, conversation_id, membership),
        {
            'kind': KIND,
            'uid': uid,
            'conversation_id': conversation_id,
            'membership': membership,
            'queued_at': queued_at,
        },
        audience=binding['audience'],
        invoker_sa=binding['invoker_sa'],
        schedule_at=queued_at + config.delay_seconds(),
        timeout=ENQUEUE_TIMEOUT_SECONDS,
    )
    if not created:
        try:
            _return_daily_slot('offers', now)  # A duplicate runs nothing, so it uses no slot.
        except Exception:
            return 'duplicate_slot_kept'  # Redis failed after a duplicate: the count stays one high, nothing ran.
        return 'duplicate'
    return 'enqueued'


@no_provider_call  # Redis and Cloud Tasks only: never holds a privacy permit's drain.
def _offer_in_background(uid: str, conversation_id: str, membership: str, now: float) -> None:
    try:
        outcome = _enqueue(uid, conversation_id, membership, now=now)
    except Exception as error:
        outcome = 'failed'
        record_fallback(
            component='other',
            from_mode='speaker_label_rerun',
            to_mode='none',
            reason='enqueue_failed',
            outcome='degraded',
            log=logger,
        )
        logger.warning('event=speaker_label_rerun stage=offer outcome=failed exception_type=%s', type(error).__name__)
    _count('offer', outcome)
    if outcome == 'unconfigured':
        record_fallback(
            component='other',
            from_mode='speaker_label_rerun',
            to_mode='none',
            reason='config_incomplete',
            outcome='degraded',
            log=logger,
        )


def _ineligible_source(conversation: Any) -> Optional[str]:
    """The in-memory part of the run's eligibility check, so a run certain to be skipped uses no cap slot."""
    if getattr(conversation, 'source', None) in CHANNEL_SOURCES:
        return 'channel_source'
    if not getattr(conversation, 'private_cloud_sync_enabled', False):
        return 'private_cloud_disabled'
    if derived_piece_ids(conversation.transcript_segments or []):
        return 'split_by_final_pass'
    return None


def _ran_out_of_time(elapsed: float, limit: float) -> bool:
    return elapsed >= limit - TIMEOUT_MARGIN_SECONDS or owner_diagnostics.resolver_ran_out_of_time()


def offer(uid: str, conversation: Any, *, elapsed: float, limit: float, budget_seconds: Optional[float]) -> None:
    """At a resolver's exit: queue one labels-only run when an End or v3 summary ran out of time. Never raises.

    Only in-memory checks run here; the Redis count and the enqueue run on ``speaker_label_offer_executor``.
    """
    try:
        if budget_seconds is not None or speaker_budget.current_path() not in OFFER_PATHS:
            return  # The 5 s identity retry, the rerun itself and every other path never queue a run.
        if limit > speaker_budget.DEFAULT_SECONDS or not _ran_out_of_time(elapsed, limit):
            return  # It already had extra time, or it did not run out of time.
        resolution = getattr(conversation, 'speaker_resolution', None)
        if getattr(resolution, 'status', None) == 'resolved' or not getattr(conversation, 'id', None):
            return
        if not config.owner_admitted(uid):
            return
        skip = _ineligible_source(conversation)
        if skip is not None:
            _count('offer', 'skipped_' + skip)
            return
        membership = _membership(conversation.transcript_segments)
        submit_with_context(
            speaker_label_offer_executor, _offer_in_background, uid, conversation.id, membership, time.time()
        )
    except ExecutorSaturatedError:
        _count('offer', 'saturated')
    except Exception as error:
        _count('offer', 'failed')
        logger.warning('event=speaker_label_rerun stage=offer outcome=failed exception_type=%s', type(error).__name__)


def skip_reason(raw: Optional[Mapping[str, Any]], conversation_id: str, membership: str) -> Optional[str]:
    """Why a stored row gets no labels-only run, or None."""
    from utils.conversations.speaker_resolution import completed_identity_retry_skip_reason

    if raw is not None and raw.get('id') != conversation_id:
        return 'id_mismatch'
    reason = completed_identity_retry_skip_reason(raw)
    if reason == 'already_resolved_owner':
        return 'already_resolved'
    if reason is not None:
        return reason
    assert raw is not None
    if (raw.get('speaker_resolution') or {}).get('status') == 'resolved':
        return 'already_resolved'
    if _membership(raw.get('transcript_segments') or []) != membership:
        return 'transcript_changed'  # A newer pass owns this conversation now and offers its own run.
    return None


def _no_final_pass(*args, **kwargs) -> None:
    return None


def _take_run_slot() -> str:
    try:
        return 'ok' if _take_daily_slot('runs', time.time()) else 'skipped_cap'
    except Exception:
        return 'skipped_cap_unavailable'  # Fails closed: no count, no run.


def _segment_is_owner(segment: Any) -> bool:
    if isinstance(segment, Mapping):
        return segment.get('is_user') is True and not segment.get('person_id')
    return getattr(segment, 'is_user', None) is True and not getattr(segment, 'person_id', None)


def _eligible_for_memory_arm(current: Mapping[str, Any], after_segments: list[dict[str, Any]]) -> bool:
    from config import historical_tier
    from database import conversations as conversations_db
    from models.finalization_owner import python_owns_finalization
    from utils.conversations.admission import PASSIVE_CONTENT_KINDS, PASSIVE_KINDS
    from utils.conversations.fragment_visibility import is_relevance_discarded
    from utils.conversations.minimum_derived import no_side_calls
    from utils.conversations.v3 import policy
    from utils.conversations.v3.word_floor import BELOW_MINIMUM_REASONS

    if not current or not python_owns_finalization(current) or not policy.memory_eligible(current):
        return False
    if current.get('status') != 'completed' or conversations_db.is_soft_deleted(current):
        return False
    if current.get('sync_merged_into') or is_relevance_discarded(current):
        return False
    if not conversations_db.is_visible_conversation(current, hide_home=True, presentation=True):
        return False
    if current.get('data_protection_level') in ('private', 'e2ee') or not current.get('private_cloud_sync_enabled'):
        return False
    if current.get('backfilled') or historical_tier.is_historical(current):
        return False
    if current.get('terminal_no_derived_effects') or current.get('home_hidden_reason') in BELOW_MINIMUM_REASONS:
        return False
    if any(current.get(key) for key in ('v3_process_pending', 'v3_unopened', 'v3_unlocked', policy.END_RECORD)):
        return False
    if current.get('kind') in PASSIVE_KINDS or current.get('content_kind') in PASSIVE_CONTENT_KINDS:
        return False
    return not no_side_calls({**current, 'transcript_segments': after_segments})


def _memory_patch_for_rerun(
    current: Mapping[str, Any],
    get_before_segments: Any,
    after_segments: list[dict[str, Any]],
) -> Optional[dict[str, Any]]:
    """Arm ``v3_memory_pending`` only on an eligible v3 row transitioning owner unknown -> known, idempotently."""
    from database import conversations_v3_processing as v3_processing

    if not _eligible_for_memory_arm(current, after_segments):
        return None
    if current.get('v3_memory_done') or current.get('v3_memories_extracted'):
        return None
    if not any(_segment_is_owner(segment) for segment in after_segments):
        return None
    before_segments = get_before_segments()
    if any(_segment_is_owner(segment) for segment in before_segments):
        return None
    content_hash = v3_processing.processing_hash({**current, 'transcript_segments': after_segments})
    if current.get('v3_memory_hash') == content_hash:
        return None
    if current.get(v3_processing.MEMORY_PENDING_FIELD) is True:
        before_hash = v3_processing.processing_hash({**current, 'transcript_segments': before_segments})
        if current.get('v3_memory_claim_until') is None or current.get('v3_memory_hash') != before_hash:
            return None
    return v3_processing.memory_patch(content_hash)


def _wake_memory(uid: str) -> None:
    from utils.conversations.v3 import triggers

    try:
        triggers.enqueue_memory(uid)
    except Exception as error:
        _count('memory', 'wake_failed')
        record_fallback(
            component='other',
            from_mode='speaker_label_rerun_memory',
            to_mode='redrive_sweep',
            reason='enqueue_failed',
            outcome='degraded',
            log=logger,
        )
        logger.warning(
            'event=speaker_label_rerun stage=memory_wake outcome=failed owner=%s exception_type=%s',
            config.owner_tag(uid),
            type(error).__name__,
        )


def run(uid: str, conversation_id: str, membership: str, queued_at: Optional[int] = None) -> dict:
    """One labels-only run. Returns ``{'outcome': ...}``; never raises."""
    from database import conversations as conversations_db
    from database import speaker_resolution_updates as identity_updates_db
    from models.conversation import Conversation
    from utils.conversations import speaker_resolution as stage

    if queued_at is not None:
        QUEUE_AGE_SECONDS.observe(max(0.0, time.time() - (queued_at + config.delay_seconds())))
    outcome = 'failed'
    armed = [False]
    started = time.monotonic()
    try:
        if not config.owner_admitted(uid):
            outcome = 'skipped_off'
            return {'outcome': outcome}
        slot = _take_run_slot()
        if slot != 'ok':
            outcome = slot
            return {'outcome': outcome}
        raw = conversations_db.get_conversation(uid, conversation_id)
        skip = skip_reason(raw, conversation_id, membership)
        if skip is not None:
            outcome = 'skipped_' + skip
            return {'outcome': outcome}
        from utils.conversations import generation_disclosure

        assert raw is not None
        if not generation_disclosure.whole(uid, raw, checked=False):
            outcome = 'skipped_ineligible'
            return {'outcome': outcome}
        conversation = Conversation(**raw)
        began = time.monotonic()
        with speaker_budget.path(speaker_budget.LABELS_PATH):
            receipt_applied = stage.resolve_speakers_for_processing(
                uid, conversation, allow_owner_audio_repair=False, final_pass_runner=_no_final_pass
            )
        RUN_SECONDS.observe(time.monotonic() - began)
        if not receipt_applied:
            outcome = 'receipt_unavailable'
            return {'outcome': outcome}
        status = getattr(conversation.speaker_resolution, 'status', None)
        if status != 'resolved':
            outcome = 'not_resolved'
            return {'outcome': outcome}

        def on_memory_armed() -> None:
            armed[0] = True
            _count('memory', 'armed')
            _wake_memory(uid)

        committed = identity_updates_db.persist_speaker_resolution_if_current(
            uid,
            conversation.model_dump(),
            expected_updated_at=raw['updated_at'],
            memory_patch_builder=_memory_patch_for_rerun,
            on_memory_armed=on_memory_armed,
        )
        outcome = 'committed' if committed else 'cas_refused'
        return {'outcome': outcome}
    except Exception as error:
        logger.warning('event=speaker_label_rerun stage=run outcome=failed exception_type=%s', type(error).__name__)
        return {'outcome': 'failed'}
    finally:
        _count('run', outcome)
        logger.info(
            'event=speaker_label_rerun stage=run outcome=%s memory_armed=%s owner=%s elapsed_s=%.1f',
            outcome,
            str(armed[0]).lower(),
            config.owner_tag(uid),
            time.monotonic() - started,
        )


def _slots() -> threading.BoundedSemaphore:
    global _SLOTS
    with _SLOTS_LOCK:
        if _SLOTS is None:
            _SLOTS = threading.BoundedSemaphore(config.concurrency())  # pyright: ignore[reportConstantRedefinition]
        return _SLOTS


def parse_task(payload: object) -> Optional[tuple[str, str, str, Optional[int]]]:
    if not isinstance(payload, dict) or payload.get('kind') != KIND:
        return None
    uid, conversation_id, membership = payload.get('uid'), payload.get('conversation_id'), payload.get('membership')
    queued_at = payload.get('queued_at')
    if (
        not isinstance(uid, str)
        or not isinstance(conversation_id, str)
        or not 0 < len(uid) <= 128
        or not 0 < len(conversation_id) <= 128
    ):
        return None
    if not isinstance(membership, str) or not re.fullmatch('[0-9a-f]{64}', membership):
        return None
    if queued_at is not None and (type(queued_at) is not int or queued_at <= 0):
        return None
    return uid, conversation_id, membership, queued_at


def try_slot() -> bool:
    """A run slot on this instance. Busy: the handler answers 409 and Cloud Tasks retries later."""
    return _slots().acquire(blocking=False)


def release_slot() -> None:
    _slots().release()


def count_dropped_busy() -> None:
    _count('run', 'dropped_busy')


def _stored_timed_out(diagnostics: Mapping[str, Any]) -> bool:
    """The stored ``current_resolver`` row of a past End or v3 summary that ran out of time at 45 s or less."""
    elapsed, limit = diagnostics.get('elapsed_seconds'), diagnostics.get('limit_s') or speaker_budget.DEFAULT_SECONDS
    path = diagnostics.get('path')
    if not isinstance(elapsed, (int, float)) or not isinstance(limit, (int, float)):
        return False
    if limit <= IDENTITY_RETRY_SECONDS or limit > speaker_budget.DEFAULT_SECONDS:
        return False
    if path is not None and path not in OFFER_PATHS:
        return False  # Older rows carry no path and are kept.
    return elapsed >= limit - TIMEOUT_MARGIN_SECONDS or owner_diagnostics.ran_out_of_time(diagnostics)


def offer_past(uid: str, conversation_ids: Iterable[str], *, execute: bool = False) -> dict:
    """Queue labels-only runs for an owner's earlier conversations whose last resolver ran out of time.

    Built for later; nothing calls it. The caller names the conversations (for example from ``resolver_exit``
    records); each is read by id and must pass the same checks as a fresh offer. ``execute=False`` only counts.
    Queued runs start ``PAST_SPACING_SECONDS`` apart.
    """
    from database import conversations as conversations_db

    counts: dict = {}
    queued = 0
    for conversation_id in conversation_ids:
        raw = conversations_db.get_conversation(uid, conversation_id)
        diagnostics = ((raw or {}).get('owner_recognition_diagnostics') or {}).get('current_resolver') or {}
        membership = _membership((raw or {}).get('transcript_segments') or [])
        reason = skip_reason(raw, conversation_id, membership)
        if reason is None and not _stored_timed_out(diagnostics):
            reason = 'not_timed_out'
        if reason is None:
            if execute:
                reason = _enqueue(
                    uid, conversation_id, membership, now=time.time(), start_offset=queued * PAST_SPACING_SECONDS
                )
                queued += reason == 'enqueued'
            else:
                reason = 'would_enqueue'
            _count('past', reason)
        counts[reason] = counts.get(reason, 0) + 1
    return counts
