"""One background labels-only speaker run after a resolver that ran out of time. Off by default.

A v3 pass or an End keeps the resolver at 45 s, so its notes keep their time. When that run stops on its time limit
without resolving, ``offer`` queues one named Cloud Task per conversation and transcript version on backend-sync's
sync-jobs queue. ``run`` reads the stored row after the pass persisted it and resolves again with the full ceiling
(``speaker_budget`` path ``labels``).

It writes only when the voices resolve, and only speaker fields, through the row-revision CAS of
``persist_speaker_resolution_if_current``: any write meanwhile (a rename, a new pass, a deletion) refuses it, and
the person's own names are applied on top. No summary, tasks, memories, pushes, mail or webhooks. No final pass
(``final_pass_runner`` is a no-op) and no owner-profile repair.

``offer_past`` queues the same run for an owner's earlier conversations. It is built for later and not wired to
any schedule.
"""

import hashlib
import logging
import re
import threading
import time
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping, Optional

from prometheus_client import Counter, Histogram

from config import speaker_label_rerun as config
from utils.conversations import speaker_budget
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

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
# A run whose resolver ended within this of its limit ran out of time.
TIMEOUT_MARGIN_SECONDS = 0.5
_SLOTS: Optional[threading.BoundedSemaphore] = None
_SLOTS_LOCK = threading.Lock()


def _count(stage: str, outcome: str) -> None:
    OUTCOMES.labels(stage=stage, outcome=outcome).inc()


def _membership(segments) -> str:
    from utils.conversations.speaker_resolution_inputs import transcript_membership

    return transcript_membership(segments)


def task_name(uid: str, conversation_id: str, membership: str) -> str:
    """One task per conversation and transcript version: Cloud Tasks refuses a second task with this name."""
    digest = hashlib.sha256(f'{uid}\0{conversation_id}\0{membership}'.encode()).hexdigest()
    return f'slr-{digest[:48]}'


def _take_daily_slot(now: float) -> bool:
    """Counts queued runs per UTC day in Redis; refuses past the cap. Fails closed."""
    from database.redis_db import create_bounded_redis_client

    key = 'speaker-label-rerun:day:' + datetime.fromtimestamp(now, timezone.utc).strftime('%Y%m%d')
    with create_bounded_redis_client(0.5) as client:
        count = int(client.incr(key))
        if count == 1:
            client.expire(key, 2 * 86400)
    return count <= config.daily_cap()


def _binding() -> Optional[dict]:
    """backend-sync's own sync-jobs queue and handler (the 120 s ceiling is set there), never the enrichment route."""
    import os

    handler = os.getenv('SYNC_TASKS_HANDLER_URL', '').strip()
    binding = {
        'queue': os.getenv('SYNC_TASKS_QUEUE', '').strip(),
        'handler': handler,
        'audience': os.getenv('SYNC_TASKS_OIDC_AUDIENCE', '').strip() or handler,
        'invoker_sa': os.getenv('SYNC_TASKS_INVOKER_SA', '').strip(),
    }
    return binding if all(binding.values()) else None


def _enqueue(uid: str, conversation_id: str, membership: str, *, stage: str, now: float) -> str:
    from utils.cloud_tasks import enqueue_named_task

    binding = _binding()
    if binding is None:
        return 'unconfigured'
    if not _take_daily_slot(now):
        return 'capped'
    queued_at = int(now)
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
    )
    return 'enqueued' if created else 'duplicate'


def offer(uid: str, conversation: Any, *, elapsed: float, limit: float, budget_seconds: Optional[float]) -> None:
    """At a resolver's exit: queue one labels-only run when it ran out of time below the ceiling. Never raises."""
    try:
        if budget_seconds is not None or speaker_budget.current_path() == speaker_budget.LABELS_PATH:
            return  # The 5 s identity retry and the rerun itself never queue another run.
        if elapsed < limit - TIMEOUT_MARGIN_SECONDS or limit > speaker_budget.DEFAULT_SECONDS:
            return  # Not out of time, or it already had extra time.
        resolution = getattr(conversation, 'speaker_resolution', None)
        if getattr(resolution, 'status', None) == 'resolved' or not getattr(conversation, 'id', None):
            return
        if not config.owner_admitted(uid):
            return
        outcome = _enqueue(
            uid, conversation.id, _membership(conversation.transcript_segments), stage='offer', now=time.time()
        )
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
    except Exception as error:
        _count('offer', 'failed')
        record_fallback(
            component='other',
            from_mode='speaker_label_rerun',
            to_mode='none',
            reason='enqueue_failed',
            outcome='degraded',
            log=logger,
        )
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


def run(uid: str, conversation_id: str, membership: str, queued_at: Optional[int] = None) -> dict:
    """One labels-only run. Returns ``{'outcome': ...}``; never raises."""
    from database import conversations as conversations_db
    from database import speaker_resolution_updates as identity_updates_db
    from models.conversation import Conversation
    from utils.conversations import speaker_resolution as stage

    if queued_at is not None:
        QUEUE_AGE_SECONDS.observe(max(0.0, time.time() - (queued_at + config.delay_seconds())))
    outcome = 'failed'
    started = time.monotonic()
    try:
        if not config.owner_admitted(uid):
            outcome = 'skipped_off'
            return {'outcome': outcome}
        raw = conversations_db.get_conversation(uid, conversation_id)
        skip = skip_reason(raw, conversation_id, membership)
        if skip is not None:
            outcome = 'skipped_' + skip
            return {'outcome': outcome}
        assert raw is not None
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
        committed = identity_updates_db.persist_speaker_resolution_if_current(
            uid, conversation.model_dump(), expected_updated_at=raw['updated_at']
        )
        outcome = 'committed' if committed else 'cas_refused'
        return {'outcome': outcome}
    except Exception as error:
        logger.warning('event=speaker_label_rerun stage=run outcome=failed exception_type=%s', type(error).__name__)
        return {'outcome': 'failed'}
    finally:
        _count('run', outcome)
        logger.info(
            'event=speaker_label_rerun stage=run outcome=%s owner=%s elapsed_s=%.1f',
            outcome,
            config.owner_tag(uid),
            time.monotonic() - started,
        )


def _slots() -> threading.BoundedSemaphore:
    global _SLOTS
    with _SLOTS_LOCK:
        if _SLOTS is None:
            _SLOTS = threading.BoundedSemaphore(config.concurrency())
        return _SLOTS


def parse_task(payload: object) -> Optional[tuple[str, str, str, Optional[int]]]:
    if not isinstance(payload, dict) or payload.get('kind') != KIND:
        return None
    uid, conversation_id, membership = payload.get('uid'), payload.get('conversation_id'), payload.get('membership')
    queued_at = payload.get('queued_at')
    if not all(isinstance(value, str) and 0 < len(value) <= 128 for value in (uid, conversation_id)):
        return None
    if not isinstance(membership, str) or not re.fullmatch('[0-9a-f]{64}', membership):
        return None
    if queued_at is not None and (type(queued_at) is not int or queued_at <= 0):
        return None
    return uid, conversation_id, membership, queued_at


def try_slot() -> bool:
    """A run slot on this instance. Busy: the handler answers 429 and Cloud Tasks retries later."""
    return _slots().acquire(blocking=False)


def release_slot() -> None:
    _slots().release()


def offer_past(uid: str, conversation_ids: Iterable[str], *, execute: bool = False) -> dict:
    """Queue labels-only runs for an owner's earlier conversations whose last resolver ran out of time.

    Built for later; nothing calls it. The caller names the conversations (for example from ``resolver_exit``
    records); each is read by id and must pass the same checks as a fresh offer. ``execute=False`` only counts.
    """
    from database import conversations as conversations_db

    counts: dict = {}
    for conversation_id in conversation_ids:
        raw = conversations_db.get_conversation(uid, conversation_id)
        diagnostics = ((raw or {}).get('owner_recognition_diagnostics') or {}).get('current_resolver') or {}
        elapsed, limit = (
            diagnostics.get('elapsed_seconds'),
            diagnostics.get('limit_s') or speaker_budget.DEFAULT_SECONDS,
        )
        timed_out = isinstance(elapsed, (int, float)) and elapsed >= limit - TIMEOUT_MARGIN_SECONDS
        membership = _membership((raw or {}).get('transcript_segments') or [])
        reason = skip_reason(raw, conversation_id, membership)
        if reason is None and not timed_out:
            reason = 'not_timed_out'
        if reason is None:
            reason = (
                _enqueue(uid, conversation_id, membership, stage='past', now=time.time())
                if execute
                else 'would_enqueue'
            )
            _count('past', reason)
        counts[reason] = counts.get(reason, 0) + 1
    return counts
