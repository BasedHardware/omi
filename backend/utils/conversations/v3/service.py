"""One named task and one renewable transaction lease per owner.

Markers are durable obligations. Dispatch failure never clears one; the sweeper
retries it. Switching admission off does not stop existing obligations.
"""

from config.llm_spend import (
    background_outline_flex_enabled,
    outline_cache_prefix_enabled,
    outline_replay_enabled,
    v3_outline_compact_reuse_enabled,
    v3_summary_first_open_gating_enabled,
    v3_unopened_delay_enabled,
)
from database import transcript_multipart
from database import conversations_v3_leases as leases
from database import conversations_v3_processing as writers
from database import conversations_v3_backfill_runs as backfill_runs
from database import conversations_v3_rederive as rederive_store

import asyncio
from collections.abc import Collection
import logging
import re
import time
from datetime import datetime, timedelta, timezone, tzinfo
from functools import partial, wraps
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from google.cloud.firestore_v1 import FieldFilter

from utils.conversations.v3 import controlled_purge, recovery_sweep, sweep_delivery, unopened
from utils.conversations import recording_intervals
from utils.conversations import end_checkpoint, media_disclosure, pre_pairing_quarantine, speaker_budget
from config import historical_tier, reliability_experiments
from utils.conversations.historical_batch import stamp_batch
from utils.conversations.summary_delivery import present
from config.conversations_v3 import (
    multipart_backfill_bound,
    multipart_transcript_write_enabled,
    bounded_pending_enabled,
    outline_tail_bleed_guard_enabled,
    outline_policy,
    controlled_recording_purge,
    released_audio_purge_paused,
    DEFAULT_BOUNDARY_SECONDS,
    HISTORICAL_SITDOWN_TIMING,
    SPEECH_LANDED_FIELD,
    boundary_seconds,
    capture_continuity_enabled,
    head_set_aside_filters,
    live_title_enabled,
    max_window_seconds,
    settle_older_enabled,
    settle_on_landing_enabled,
    wake_coalesce_cohort,
    size_quarantine_enabled,
    size_quarantine_filters,
    stretch_cohesion_enabled,
    transcript_size_cap_enabled,
)
from utils.conversations.v3.triggers import enqueue, changed, enqueue_memory
from utils.conversations.v3.renewal import renew_until_done, leased_work
from database import conversations as conversations_db, conversations_v3 as store, conversations_v3_fence as fence
from config.firestore_size_limit import firestore_size_limit
from database.account_deletion_marker import get_user_deletion_wipe_status
from database.conversation_markers import ConversationMarkersUnavailable
from database.conversations_v3_row_codec import ESTIMATE_MARK
from database.transcript_pointer import MultipartTranscriptUnreadable
from database import (
    batch_go_privacy,
    batch_pipeline_purge,
    conversation_batch_purge_jobs as batch_purge_jobs,
    legal_holds,
)
from database.firestore_write_probe import suspend_committed_write_count
from utils import cloud_tasks
from utils.other import storage
from models.conversation import Conversation
from models.conversation_enums import ConversationStatus
from models.finalization_owner import FinalizationOwnedElsewhere, python_owns_finalization
from utils.conversations.v3 import adoption, silent_finish
from utils.sync.custody_keep_metrics import record_custody_cohort_signal
from utils.conversations.v3 import (
    park_observation,
    card_trace,
    wake_attribution,
    Conflict,
    SiblingReads,
    UnlockedPage,
    outline,
    planner,
    models,
    metrics,
    policy,
    visibility,
    context,
)
from utils.conversations.v3 import finish_delivery, finish_stream
from utils.conversations.v3 import manual_cuts, refinement, preview_wakes, rederive_plan, summary_wake, wake_coalesce
from utils.conversations.v3 import finish_landing, handoff, pass_budget, pass_timing, quiet_server, triggers
from utils.conversations.v3 import end_priority, end_record, end_requests, live_tail, locked_append, size_check
from utils.conversations.v3 import capture_device, capture_timezone, late_absorb, outline_calls, owner_language, retitle
from utils.conversations.v3 import outline_replay, outline_reuse, pending_hold, quiet_late, size_park
from utils.llm import margin_attribution
from utils.conversations.v3 import full_card
from utils.conversations.v3.word_floor import MIN_TASK_WORDS, has_unspaced_script, text_word_count
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.executors import run_blocking, db_executor, llm_executor, postprocess_executor, storage_executor
from database.firestore_retry import FIRESTORE_NO_RETRY
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

# Live capture keeps appending to its recording while a pass runs, so the commit's revision fence
# loses these races routinely. They answer the task and wake the owner again at the next minute
# (one coalesced named task per owner-minute) instead of burning Cloud Tasks attempts on a 500.
OUTLINE_BACKGROUND_BUDGET_SECONDS = 110
OUTLINE_MIN_FLEX_BUDGET_SECONDS = 58  # 45s Standard + 12s Flex + 1s dispatch
OUTLINE_PUBLICATION_RESERVE_SECONDS = 15
OUTLINE_PUBLICATION_DEADLINE = timedelta(hours=2)

# end_priority.YIELD_REASON: a background pass that stepped aside for a waiting End takes the same way out.
RACES = frozenset({'source_changed', 'lease_lost', 'interval_evidence_unavailable', end_priority.YIELD_REASON})
RACE_RETRY = timedelta(minutes=1)

# Conflicts that fail identically until the data or code changes. Other races (summary/processing
# source changes) stay retryable errors.
BLOCKED = frozenset(
    {
        'target_exists',
        'target_deleted',
        'multiple_open_conversations',
        'v3_source_closure_budget',
        'v3_derived_budget',
        'v3_multipart_budget',
        'v3_multipart_writer_disabled',
        'recording_decode_unavailable',
        'account_deletion',
        'document_too_large',
        'request_too_large',
        'backfill_partition_budget',
        'remove_not_backfilled',
        'rederive_mixed_runs',
        'backfill_source_unreadable',
        'backfill_native_finish_unsupported',
        'backfill_donor_unclaimed',
        'backfill_rederive_linked_claims',
        'rederive_live_open',
        'rederive_live_boundary',
        'rederive_live_outline_failed',
        'rederive_live_coverage',
        'rederive_live_donor_tasks',
        'rederive_live_range_overflow',
        'rederive_live_timing',
        'rederive_live_landing_unknown',
    }
)


# A blocked owner's earlier passes may have committed windows that still owe notes; draining them is
# safe for every reason except a pending account deletion.
NO_DRAIN = frozenset({'account_deletion'})


owner_tag = metrics.owner_tag


def redacted_cause(error):
    """The blocking error's cause: its type, plus the size limit and byte counts for a Firestore size error.

    Never the raw message: Firestore names the document path (owner and conversation ids).
    """
    detail = getattr(error, 'detail', '')  # kinds and counts the conflict itself supplied, never ids
    cause = getattr(error, '__cause__', None)
    if cause is None:
        return detail or '-'
    text = str(cause)
    kind = firestore_size_limit(text)  # pure string checks: this runs on the event loop
    if not kind:
        return ' '.join(filter(None, (type(cause).__name__, detail)))
    sizes = ','.join(n.replace(',', '') for n in re.findall(r'(\d[\d,]*) bytes', text)) or '-'
    return ' '.join(filter(None, (f'{type(cause).__name__} limit={kind} bytes={sizes}', detail)))


def _observe_recent_park(reason, recordings):
    if park_observation.recent_speech(recordings, datetime.now(timezone.utc)):
        metrics.RECENT_SPEECH_BLOCKED.labels(reason).inc()


def _count_blocked(reason, since, on_open, recordings):
    # An open skips the backoff: left out, or one person who opens the app often would count as several.
    counts = since and not on_open and reason != 'account_deletion'
    day = counts and datetime.now(timezone.utc) - since >= timedelta(days=1)
    metrics.safe_metric(lambda: metrics.BLOCKED.labels(reason, 'over_a_day' if day else 'under_a_day').inc())
    if counts:
        metrics.safe_metric(lambda: _observe_recent_park(reason, recordings))


def _record_account_deletion_blocked(report):
    metrics.safe_metric(lambda: metrics.RECONCILES.labels('blocked').inc())
    metrics.safe_metric(lambda: metrics.BLOCKED.labels('account_deletion', 'under_a_day').inc())
    report['blocked_reason'] = 'account_deletion'
    return 'blocked'


async def _drain_blocked(uid, reason, lane=handoff.BACKGROUND):
    if reason in NO_DRAIN:
        return
    try:
        await drain_processing(uid, **({'lane': lane} if lane != handoff.BACKGROUND else {}))
    except pass_budget.PassBudgetSpent:
        raise
    except Exception as error:
        metrics.safe_metric(
            lambda: logger.warning('v3 reconcile blocked drain failed exception_type=%s', type(error).__name__)
        )


def recording_short_path(fn):
    @wraps(fn)
    def guarded(uid, language_code, conversation, *args, **kwargs):
        if isinstance(conversation, Conversation) and not conversation.python_finalization_owned:
            raise FinalizationOwnedElsewhere()
        if not policy.flag(conversation, 'recording'):
            if policy.flag(conversation, 'v3_derived') and not fence.current():
                from utils.conversations.v3.processing import run_external

                return run_external(fn, uid, language_code, conversation, *args, **kwargs)
            return fn(uid, language_code, conversation, *args, **kwargs)
        # Import the lifecycle owner lazily: lifecycle also calls this module at
        # intake. No model, entitlement, notes, derived side effect or webhook.
        from utils.conversations import lifecycle
        from utils.conversations.process_conversation import DerivedEffectsDisposition

        if kwargs.get('derived_effects_disposition_observer'):
            kwargs['derived_effects_disposition_observer'](DerivedEffectsDisposition.TERMINAL_NO_DERIVED_EFFECTS)

        if kwargs.get('before_persist'):
            kwargs['before_persist'](conversation)
        persisted = lifecycle.complete(uid, conversation.id)
        current = conversations_db.get_conversation(uid, conversation.id)
        if current is not None and not python_owns_finalization(current):
            raise FinalizationOwnedElsewhere()
        if current and current.get('status') == 'completed':
            persisted = True
        if persisted:
            changed(
                uid,
                conversation.id,
                source='finalize',
                manual_end=kwargs.get('trigger') is not None
                and getattr(kwargs['trigger'], 'value', '') == 'client_finalize',
            )
            conversation.status = ConversationStatus.completed
        if kwargs.get('persistence_observer'):
            kwargs['persistence_observer'](persisted)
        return conversation

    return guarded


def _match(window, existing, used, *, preferred=None):
    start, end = window['lines'][0]['start'], window['lines'][-1]['end']
    published = window.get('_published_ids', ())
    candidates = [
        r
        for r in existing.values()
        if r['id'] not in used and (r['id'] not in published or r.get('deleted'))
        # A live re-derive's protected rows keep their own lines; they never absorb a window.
        and not r.get('_v3_protected')
        and r.get('started_at')
        and r.get('finished_at')
        and r['started_at'] <= end
        and r['finished_at'] >= start
    ]
    # Published claimants are assigned by the planner. Time matching is the fallback
    # for live rows, legacy rows without claims or playback, and deletion tombstones.
    return min(candidates, key=lambda r: (r['id'] != preferred, r['started_at'])) if candidates else None


def _revoked_native_window(row, recordings):
    binding = row.get(policy.NATIVE_MANUAL_BINDING)
    source = recordings.get(binding.get('recording_id')) if isinstance(binding, dict) else None
    return bool(
        source
        and row.get('v3_process_pending')
        and not row.get('v3_notes_written')
        and not row.get(policy.NATIVE_MANUAL_NOTES_VISIBILITY)
        and policy.native_manual_binding(source) != binding
    )


def _backfill_runs(window, recordings):
    """The backfill runs whose donors contributed this window (live builder passes included), in line order."""
    found = []
    for line in window['lines']:
        source = recordings.get(line['conversation_id']) or {}
        run = source.get('_v3_backfill_run') or source.get('v3_backfill_run')
        if run and run not in found:
            found.append(run)
    return found


def historical_stretches(eligible, now, *, since, until, internal_end=False):
    """Build settled stretches and verify the partition edge using actual speech bounds."""
    silence_gap, lock_delay = (timedelta(seconds=value) for value in HISTORICAL_SITDOWN_TIMING)
    for row in eligible:
        if any(str(segment.get('text') or '').strip() for segment in row.get('transcript_segments') or ()):
            landed = row.get(SPEECH_LANDED_FIELD)
            if not isinstance(landed, datetime) or landed.utcoffset() is None:
                raise Conflict('rederive_live_landing_unknown')
    groups = outline.stretches(
        eligible,
        now,
        silence_gap=silence_gap,
        lock_delay=lock_delay,
        settle_on_landing=True,
        max_window=timedelta(seconds=max_window_seconds()),
    )
    # Metadata finished_at can lag a late transcript. Reserve a full silence gap on the left
    # of an internal seam and verify the right side starts at or after it.
    latest = until - silence_gap if internal_end else until
    if any(group['lines'][0]['start'] < since or group['end'] > latest for group in groups):
        raise Conflict('rederive_live_boundary')
    if any(not group['locked'] for group in groups):
        raise Conflict('rederive_live_open')
    return groups


def _outline_route(group, flex_owner_deadline):
    """(Flex budget in ms, route label). The label is 'flex' when the budget admits Flex, else why it does not."""
    if flex_owner_deadline is None:
        return 0, 'not_background'
    if not group['finished']:
        return 0, 'unfinished'
    if group['manual_end']:
        return 0, 'manual_end'
    seconds = flex_owner_deadline - time.monotonic()
    route = 'pass_window'
    seconds_to_publish = (group['end'] + OUTLINE_PUBLICATION_DEADLINE - datetime.now(timezone.utc)).total_seconds()
    # Hold Flex back only while close + 2h can still be met. A stretch already past it (a re-outline after a
    # preceding stretch changed, late-landing speech, a stored outline without a lines key) has no publication
    # deadline left to protect, so only the pass window bounds its Flex attempt.
    if seconds_to_publish > 0 and seconds_to_publish - OUTLINE_PUBLICATION_RESERVE_SECONDS < seconds:
        seconds = seconds_to_publish - OUTLINE_PUBLICATION_RESERVE_SECONDS
        route = 'publication_deadline'
    budget_ms = int(seconds * 1000)
    return budget_ms, 'flex' if budget_ms >= OUTLINE_MIN_FLEX_BUDGET_SECONDS * 1000 else route


def _outline_flex_budget(group, flex_owner_deadline):
    return _outline_route(group, flex_owner_deadline)[0]


async def _derive_outline(
    uid,
    key,
    token,
    group,
    messages,
    fingerprint,
    report,
    *,
    cohesion,
    silence_gap,
    preview_key,
    flex_owner_deadline,
    end_watch=None,
    tz: tzinfo = timezone.utc,
    call_labels=None,
    save_extra=None,
    replay=None,
    ownership=None,
):
    keyed = {'key': key} if key != 'builder' else {}
    source_ids = tuple(dict.fromkeys(line['conversation_id'] for line in group.get('lines', ())))
    ranges = {'expected_ranges': group['_ranges']} if group.get('_ranges') else {}
    background_attempt = False

    def record_attempt(route):
        metrics.outline_routed(route)
        metrics.MODEL_CALLS.labels('outline').inc()
        metrics.outline_called(call_labels)
        report['outline_calls'] = report.get('outline_calls', 0) + 1

    async def claim_background_attempt():
        nonlocal background_attempt
        budget_ms = _outline_flex_budget(group, flex_owner_deadline)
        if budget_ms < OUTLINE_MIN_FLEX_BUDGET_SECONDS * 1000:
            return 0
        await end_priority.before_model_call(end_watch)
        background_attempt = await run_blocking(
            db_executor, store.outline_attempt, uid, token, fingerprint, source_ids, preemptible=True, **ranges
        )
        if not background_attempt:
            return 0
        await run_blocking(db_executor, leases.require_current, uid, key, token)
        budget_ms = _outline_flex_budget(group, flex_owner_deadline)
        if budget_ms < OUTLINE_MIN_FLEX_BUDGET_SECONDS * 1000:
            return 0
        record_attempt('flex')
        return budget_ms

    paid_digest = None
    try:
        if outline_cache_prefix_enabled():
            # Keep the existing result-cache key across prompt and transport experiments.
            messages = (
                outline.messages(group, tz, cohesion=cohesion, silence_gap=silence_gap, cache_prefix=True)
                + messages[2:]
            )
        if replay is not None:
            rows, policy_key, recordings = replay
            paid_digest = outline_replay.digest(uid, group, messages, policy_key, recordings)
            if paid_digest:
                repeated = outline_replay.lookup(rows, paid_digest, messages)
                if repeated is not None:
                    report['outline_cache_hits'] = report.get('outline_cache_hits', 0) + 1
                    return repeated, {'replay_only': True}
        # The preference only goes to a new call. Existing outlines and replay keys stay valid.
        if ownership and group.get('lines') and not group.get('_restricted'):
            owner = ownership.owner_of(group['lines'][0])
            title = (owner.get('structured') or {}).get('title') if owner else None
            if title and owner.get(policy.LIVE_TITLE_STATE) == 'published' and policy.live_title_candidate(owner):
                messages = models.prefer_early_name(messages, title)
        content = None
        route = 'flex'
        if _outline_flex_budget(group, flex_owner_deadline) < OUTLINE_MIN_FLEX_BUDGET_SECONDS * 1000:
            route = _outline_route(group, flex_owner_deadline)[1]
        if route == 'flex':
            await run_blocking(
                db_executor,
                models.require_current_generated_compute,
                'conversation_v3_outline',
                uid=uid,
                provider='openai',
                allow_byok=False,
            )
            try:
                content = await models.background_outline(uid, messages, claim=claim_background_attempt)
            finally:
                if background_attempt:
                    await run_blocking(db_executor, leases.mark_llm_preemptible, uid, key, token, False)
            if content is None:
                route = 'claim_refused'
        if content is None:
            await end_priority.before_model_call(end_watch)
            if not await run_blocking(
                db_executor, store.outline_attempt, uid, token, fingerprint, source_ids, **keyed, **ranges
            ):
                return [{**entry, '_outline_failed': True} for entry in outline.fallback(group)], {}
            record_attempt(route)
            content = await leased_work(uid, key, token, llm_executor, models.outline, uid, messages)
    except RuntimeError as error:
        if str(error) != 'v3_lease_lifetime_exhausted':
            raise
        content = ''

    preview_fields = {}
    try:
        entries = outline.parse(content, group)
        saved: dict[str, Any] = (
            {**keyed, 'extra': save_extra(entries)} if save_extra else keyed
        )  # its lines key and growth baseline
        if preview_key and not group['locked']:
            preview_fields = {'preview_key': preview_key, 'anchors': outline.preview_anchors(group, entries)}
            saved = {**saved, 'key': key, 'preview': preview_fields}
        if paid_digest:
            saved['extra'] = {**saved.get('extra', {}), 'paid_digest': paid_digest}
            preview_fields = {**preview_fields, 'paid_digest': paid_digest}
        await run_blocking(db_executor, store.save_outline, uid, token, fingerprint, entries, **saved)
        return entries, preview_fields
    except (ValueError, KeyError, TypeError):
        metrics.RECONCILES.labels('outline_fallback').inc()
        return [{**entry, '_outline_failed': True} for entry in outline.fallback(group)], preview_fields


async def _renew_lease(uid, key, token, clock=None):
    """Renew the pass's lease. ``clock`` (experiment lean_builder_pass) holds when the pass last took or
    renewed it: the renewal is then skipped until a third of the lease's life has passed, the cadence the
    keeper of a paid call uses. Every lease-fenced write still checks the token and the expiry itself."""
    if clock is not None and time.monotonic() - clock[0] < leases.LEASE_SECONDS / 3:
        return
    await run_blocking(db_executor, leases.renew, uid, key, token)
    if clock is not None:
        clock[0] = time.monotonic()


async def _release_reconcile_lease(uid, key, token, *, primary_failed):
    try:
        await run_blocking(db_executor, leases.release, uid, key, token)
    except Exception as error:
        if not primary_failed:
            raise
        metrics.safe_metric(
            lambda: logger.warning('v3 reconcile lease release failed exception_type=%s', type(error).__name__)
        )


# The bounded load ladder as (pending, unlocked, total) seed ceilings: the full page, eight seeds, one seed of each
# kind, then one seed of either kind (the single lanes). A commit-time locked-closure batch cap re-enters at the
# next ceiling below the seeds the pass read, so a pass re-enters at most three times and parks at one seed.
SEED_CEILINGS = ((32, 8, 40), (8, 8, 16), (1, 1, 2), (1, 1, 1))


def _seed_limits(options):
    pending = options.get('pending_limit', 32)
    return pending, options.get('unlocked_limit', min(8, pending))


def _within(options, ceiling):
    pending, unlocked = _seed_limits(options)
    return pending <= ceiling[0] and unlocked <= ceiling[1] and pending + unlocked <= ceiling[2]


async def _load_live_batch(
    uid, token, parked, unlocked_page=None, seed_ceiling=None, sibling_reads=None, lease_row=None, clock=None, **load
):
    """Reduce pending seeds without clipping any selected source's ownership closure.

    ``seed_ceiling`` is the retry after a commit-time locked-closure batch cap: only the ladder's attempts within
    that (pending, unlocked, total) ceiling run. Every attempt shares the pass's ``sibling_reads`` and ``load``
    (``store.load`` options: the settlement clock).

    ``lease_row`` and ``clock`` are experiment lean_builder_pass: the lease document the pass's own claim
    wrote, and when it was taken. With them the first load reuses that document and the pending page the
    terminal scan read, and fetches closure sources in batched reads."""
    sibling_reads = sibling_reads or SiblingReads()
    marked = parked in store.BOUNDED_RETRY_REASONS
    if marked:
        # Spend a legacy park's one early attempt under this lease before any paid work.
        await run_blocking(db_executor, store.mark_bounded_attempt, uid, token)
    pending_page = None
    if lease_row is not None:
        remembered, pending_page = await run_blocking(
            db_executor, store.clear_terminal_pending, uid, token, lease_row=lease_row
        )
    else:
        remembered = await run_blocking(db_executor, store.clear_terminal_pending, uid, token)
    budget_reasons = {'v3_derived_budget', 'v3_source_closure_budget'}
    sizes = (32, 8, 1)
    if parked == 'document_too_large' or remembered == 1:
        sizes = (1,)
    elif parked in budget_reasons or remembered == 8:
        sizes = (8, 1)
    attempts: list[dict[str, Any]] = [{'pending_limit': size} if size < 32 else {} for size in sizes]
    if unlocked_page is not None:
        # One pending and one unlocked seed can overflow together while each fits alone. Seed one lane at a
        # time, leading with the other lane on alternate minutes so neither starves the other.
        lanes = [{'pending_limit': 1, 'unlocked_limit': 0}, {'pending_limit': 0, 'unlocked_limit': 1}]
        attempts += lanes[::-1] if datetime.now(timezone.utc).minute % 2 else lanes
    if seed_ceiling is not None:
        attempts = [options for options in attempts if _within(options, seed_ceiling)]
        if not attempts:
            raise Conflict('v3_derived_budget')
    overflow = None
    # The pending recording whose own lane (one pending seed, no unlocked seed) overflowed a closure budget, and
    # whether this pass's lane without a pending seed loaded nothing at all: no open window and no unlocked row.
    # Only then was the overflowing load the head's closure and nothing else, so only then does it answer for the
    # park. Beside an open window the two could overflow together while each fits alone.
    head, bare = None, False
    for index, options in enumerate(attempts):
        try:
            extra: dict[str, Any] = {**load, **({'unlocked_page': unlocked_page} if unlocked_page is not None else {})}
            if lease_row is not None:
                extra['batch_gets'] = True
                if not index:
                    # Only the first attempt: a retry down the ladder reads the pending page and the lease anew.
                    extra['pending_page'] = pending_page
                    if not marked:
                        extra['lease_state'] = lease_row
            result = await run_blocking(
                db_executor, store.load, uid, **options, **extra, lease_token=token, sibling_reads=sibling_reads
            )
        except Conflict as error:
            if str(error) in budget_reasons and unlocked_page is not None:
                error.pulled = tuple(sorted(unlocked_page.fenced))
            if str(error) in budget_reasons and _seed_limits(options) == (1, 0) and unlocked_page is not None:
                # Not when this very load also held an open window (one that opened since the other lane ran),
                # or pulled a set-aside head back in: the overflow is then not the seed's own.
                own = not unlocked_page.independent and not unlocked_page.fenced
                head = unlocked_page.pending_ids[0] if own and len(unlocked_page.pending_ids) == 1 else None
            if index == len(attempts) - 1 or str(error) not in budget_reasons:
                raise _pinned(error, head, bare)
            overflow = error
            await _renew_lease(uid, 'builder', token, clock)
        else:
            if _lane_without_seed(options, unlocked_page):
                bare = bare or not (options['pending_limit'] or result[0] or result[1])
                # A lane with nothing of its own to load is not progress: the overflow still stands and
                # an empty commit would clear the park. Try the other lane, or park on the overflow.
                if index == len(attempts) - 1:
                    raise _pinned(overflow or Conflict('v3_derived_budget'), head, bare)
                continue
            size = options.get('pending_limit', 32)
            if size < 32:
                lane = f" unlocked_limit={options['unlocked_limit']}" if 'unlocked_limit' in options else ''
                logger.info('event=v3_bounded_pending pending_limit=%d%s', size, lane)
            # Only a pass that seeded pending rows may change the remembered pending page.
            return (*result, size or None)
    raise AssertionError('bounded pending batch sizes are empty')


def _pinned(error, head, bare):
    """``error`` naming the pending recording it is pinned on (Conflict.head), when the pass proved one: the lane
    without the pending seed loaded nothing (``bare``), so the overflowing load was the head's closure alone."""
    if str(error) in store.HEAD_BUDGET_REASONS:
        error.head = head if bare else None
    return error


def _smaller_seed_ceiling(error, page, ceiling=None):
    """The next SEED_CEILINGS step after a commit-time locked-closure batch cap, or None to park.

    Chosen from the seeds of both kinds the pass actually read, so a page that held one seed parks without
    repeating the load and outline. It is strictly below the pass's own ceiling, so the retries cannot loop."""
    if not isinstance(error, store.LockedBatchCap) or page is None:
        return None
    pending, unlocked = page.seeds
    if pending + unlocked <= 1:
        return None
    following = SEED_CEILINGS[1] if pending > 8 else SEED_CEILINGS[2] if pending + unlocked > 2 else SEED_CEILINGS[3]
    if ceiling is not None and following[2] >= ceiling[2]:
        return None
    return following


_SIZE_ERROR_DOCUMENT = re.compile(r"/documents/users/[^/]+/conversations/([^/'\"\\\s]+)")


def size_error_document(error):
    """The conversation id a Firestore document-size rejection names, or None. Never logged: it holds ids.

    Pure string checks: this runs on the event loop.
    """
    text = str(error) if error is not None else ''
    match = _SIZE_ERROR_DOCUMENT.search(text) if firestore_size_limit(text) == 'document' else None
    return match.group(1) if match else None


def _size_detail(error, recordings, existing, rows):
    """What a size park may log about the rejected document (#27655): who refused it, the builder's own
    estimate before the write was sent or Firestore, and what the document is to the commit. No ids."""
    by = 'estimate' if ESTIMATE_MARK in str(error) else 'firestore'
    doc = size_error_document(error)
    planned = next((row for row in rows if row['id'] == doc), None)
    if doc in recordings:
        source = recordings[doc]
        what = f"recording pending={bool(source.get('v3_pending'))} claims={len(source.get('claims') or [])}"
    elif planned is not None:
        prior = existing.get(doc)
        state = 'new' if prior is None else 'unlocked' if planner.is_unlocked(prior) else 'locked'
        what = f"row_{state} sources={len(planned.get('v3_recording_ids') or [])}"
    else:
        what = 'unnamed' if doc is None else 'other'
    return f'by={by} doc={what}'


def _size_quarantine(reason, pending_limit, page, commit, oversized):
    """The pending recordings a rejected commit sets aside for size (SCA-2918, #27655), or ().

    A pending recording Firestore names is set aside on its own, on any pass. Otherwise only a one-seed pass
    sets anything aside, through the seed attribution below.

    A one-seed park otherwise re-seeds the same oldest recording every backoff and freezes the owner's
    whole backlog behind it. Quarantine needs positive attribution: Firestore must name the oversize
    document (``oversized``), and it must be the seed, a row the seed claims or feeds, or a source the
    commit writes for those rows. Nothing the load pulls in on its own (the open window and unlocked seeds)
    reaches, through claims, time neighbours and sources transitively, is charged to the seed: it loads on every pass, so
    quarantining seeds would only walk healthy ones into the same rejection. The set is the seed plus the
    pending sources the commit writes for the seed's rows: they would be seeded into the same rejection.
    Recordings only loaded alongside (time siblings of unrelated rows) are not set aside. ``commit`` is the
    (recordings, existing rows, planned rows) of the rejected commit.
    """
    if reason != 'document_too_large' or not size_quarantine_enabled() or oversized is None or not commit:
        return ()
    recordings, existing, planned = commit
    if (recordings.get(oversized) or {}).get('v3_pending'):
        # Firestore named a pending recording itself: it has no room for the claims any plan of its speech adds,
        # whichever seed or open window loaded it (#27655). It alone is set aside; while held, a closure that
        # still loads it plans only its claimed lines (store.freeze_size_held), so it cannot block the pass again.
        return (oversized,)
    if pending_limit != 1 or page is None or len(page.pending_ids) != 1:
        return ()
    (seed,) = page.pending_ids
    reached = size_park.reached(page.independent, recordings, existing, planned, page.neighbours)
    if seed not in recordings or oversized in reached:
        return ()
    rows = {c.get('conversation_id') for c in recordings[seed].get('claims') or [] if isinstance(c, dict)}
    rows |= {row['id'] for row in planned if seed in (row.get('v3_recording_ids') or ())}
    rows.discard(None)
    fed = {rid for row in planned if row['id'] in rows for rid in row.get('v3_recording_ids') or ()}
    members = {seed} | {
        rid
        for rid, recording in recordings.items()
        if rid in fed
        or any(isinstance(c, dict) and c.get('conversation_id') in rows for c in recording.get('claims') or [])
    }
    if oversized not in rows | members:
        return ()
    return (seed, *sorted(rid for rid in members - {seed} if recordings[rid].get('v3_pending')))


def _quarantine_park(error, pending_limit, page, *, uid=None):
    """record_blocked's quarantine argument for a blocked pass: empty unless its rejection is attributable."""
    commit = error.size_commit if isinstance(error, Conflict) else None
    oversized = size_error_document(error.__cause__)
    filtering = isinstance(error, Conflict) and head_set_aside_filters()
    size = filtering and str(error) == 'document_too_large' and page is not None
    found = _size_quarantine(str(error), pending_limit, page, commit, oversized)
    if found:
        # Without the reason, another copy of the talk these recordings hold would get its own card.
        feeds = size and commit and full_card.closed({oversized}, commit[1])
        feeds = feeds and uid and store.full_card_rule(uid, unknown=True)
        return {'quarantine': found, **({'full_card': True} if feeds else {})}
    if size and pending_limit == 1 and commit and (feeding := full_card.refused(commit[0])):
        # The seed is a neighbour whose own talk looks open, because the next recording is not loaded. What a stored
        # conversation still going on reaches is not held: the wearer may still be talking.
        talking = full_card.going_on(page.independent, commit[1], datetime.now(timezone.utc))
        if oversized not in size_park.reached(talking, *commit, page.neighbours):
            return {'quarantine': feeding, 'full_card': True}
    if size and commit and page.fenced:
        return {'pulled': tuple(sorted(page.fenced))}
    if size and uid and pending_limit == 1 and commit and oversized:
        if f"/documents/users/{uid}/conversations/{oversized}'" not in str(error.__cause__):
            return {}
        head = size_park.indirect_head(page, commit, oversized)
        if head:
            return {'size_head': head}
    back = sorted(set(error.feeders) & page.fenced) if filtering and page is not None else ()
    if back:
        # Set-aside heads the load pulled back in fed the deleted id again: their hold ends, as below.
        return {'pulled': tuple(back)}
    if filtering and error.head:
        return {'head': error.head}
    # ... or one whose load pulled set-aside heads back in: record_blocked ends their hold.
    pulled = error.pulled if filtering else ()
    return {'pulled': pulled} if pulled else {}


async def _record_park(uid, token, error, reason, pending_limit, page, recordings, *, on_open, derive):
    since = None
    if not derive:
        # A backfill conflict must not park the owner's live builder.
        evidence = await run_blocking(db_executor, _quarantine_park, error, pending_limit, page, uid=uid)
        if not on_open and reason in ('document_too_large', 'request_too_large'):
            commit, indirect = getattr(error, 'size_commit', None), evidence.get('size_head')
            metrics.safe_metric(
                lambda: evidence.update(
                    rejected_kind=park_observation.rejected_kind(
                        reason, commit, size_error_document(error.__cause__), indirect
                    )
                )
            )
        if not on_open and reason != 'account_deletion':
            metrics.safe_metric(
                lambda: evidence.update(
                    speech_finish=park_observation.speech_finish(recordings, datetime.now(timezone.utc))
                )
            )
        since = await run_blocking(db_executor, store.record_blocked, uid, token, reason, on_open=on_open, **evidence)
    _count_blocked(reason, since, on_open, recordings)


def _lane_without_seed(options, page):
    if 'unlocked_limit' not in options or page is None:
        return False
    return not page.seeds[0 if options['pending_limit'] else 1]


def _keeps_unselected_outlines(custom_timing, on_open, page):
    """A partial pass keeps the cached outlines of groups it did not select, including unvisited unlocked windows."""
    return bool(custom_timing and on_open) or bool(page is not None and page.remaining)


async def _wake_unvisited_unlocked(uid, page, token, scheduled_at=None):
    now = datetime.now(timezone.utc)
    if page is not None and page.remaining and (scheduled_at is None or scheduled_at <= now):
        # An omitted window may already be due. Its next scan cannot depend on
        # the selected groups' deadlines or on the presence of pending recordings.
        scheduled_at = now + timedelta(minutes=1)
        # Named apart from the plain minute wake (lease token or owner-minute), so an earlier one cannot swallow it.
        kind = wake_coalesce.continuation_name('unvisited', token)
        await run_blocking(db_executor, enqueue, uid, source='self_unvisited', at=scheduled_at, **kind)
    return scheduled_at


async def _wake_after_backoff(uid, page, token):
    """A parked paged pass's unlocked windows carry no pending marker for the sweep to find, and its
    next-minute continuation lands inside the backoff. Wake the owner when the backoff ends."""
    if page is None:
        return
    until, _ = await run_blocking(db_executor, store.backoff_state, uid)
    at = max(until or datetime.now(timezone.utc), datetime.now(timezone.utc)) + timedelta(seconds=5)
    kind = wake_coalesce.continuation_name('backoff', token)
    await run_blocking(db_executor, enqueue, uid, source='self_backoff', at=at, **kind)


def _measure_reconcile_writes(run):
    @wraps(run)
    async def measured(*args, **kwargs):
        if kwargs.get('_pass', 0) or kwargs.get('_seed_ceiling'):  # The outer pass owns the whole chain.
            return await run(*args, **kwargs)
        caller = 'backfill' if kwargs.get('derive') else 'on_open' if kwargs.get('on_open') else 'builder'
        with metrics.measure_reconcile_writes(caller):
            return await run(*args, **kwargs)

    return measured


def _exclude_unclaimed_backfill_donors(recordings, rows, *, rederive):
    claimed = {rid for row in rows for rid in row.get('v3_recording_ids') or []}
    # Keep unclaimed legacy rows visible. Converting them would hide the speech without a replacement.
    unclaimed = [rid for rid, row in recordings.items() if '_v3_backfill_prior' in row and rid not in claimed]
    for rid in unclaimed:
        recordings.pop(rid)
    # Re-derive may retire the existing copy. A converted donor needs a replacement before that can happen.
    if rederive and any(rid not in claimed for rid, row in recordings.items() if row.get('_v3_derive')):
        raise Conflict('backfill_donor_unclaimed')
    return unclaimed


def _can_reuse_unpinned_outline(group, ownership: planner.Ownership) -> bool:
    lines = group['lines']
    owner = ownership.owner_of(lines[0])
    if owner is None or owner['id'] not in ownership.locked_ids or not group['finished']:
        return False
    # planner.preserve_finished_windows takes kind from the retained owner. Keep
    # every line within that owner's existing window and leave new speech to the model.
    if (
        ownership.locked_run_end(lines, 0) != len(lines)
        or lines[0]['start'] < owner['started_at']
        or group['end'] > owner['finished_at']
        or not owner.get('outline_kind')
    ):
        return False
    structured = owner.get('structured') or {}
    covered = owner.get('summary_covers_through')
    return bool(
        owner.get('title_locked')  # planner.build takes the prior title and emoji
        and structured.get('overview')  # planner.build falls back to the outline line for an empty overview
        and covered
        and covered >= owner['finished_at']  # planner.build keeps the summary's sections and participants
    )


PLACEHOLDER_OUTLINE = {
    'first_line': 1,
    'title': '',
    'line': '',
    'kind': 'conversation',
    'people': [],
    'sections': [],
    'emoji': '💬',
}


async def _outlines_by_lines(
    uid,
    key,
    token,
    groups,
    cached,
    report,
    *,
    policy_name,
    silence_seconds,
    silence_gap,
    cohesion,
    custom_timing,
    on_open,
    unlocked_page,
    retry_failed_outlines,
    preserve_open_cache,
    evidence,
    flex_owner_deadline,
    clock,
    end_watch,
    derive,
    recordings=None,
    quarantine_anchor=None,
    ownership=None,
    early_ownership=None,
):
    """A stretch's outlines under ``OMI_V3_OUTLINE_POLICY`` ``key`` (the default) and ``key_np``.

    A stored outline is found by what was said alone (``context.lines_key``, which is also its stored
    fingerprint), and stored outlines of stretches this pass did not visit are kept. The account background
    (profile, bound people, the day's earlier titles) is read only for a model call. ``key_np`` also leaves the
    preceding conversation out of the key; it stays in the prompt.
    """
    if retry_failed_outlines:
        cached = [row for row in cached if not any(entry.get('_outline_failed') for entry in row['entries'])]
    prior_rows = cached
    replay = None
    if not derive and recordings is not None and outline_replay_enabled():
        rows = {row['paid_digest']: row for row in cached if row.get('replay_only')}
        replay = (
            rows,
            (policy_name, cohesion, silence_seconds, custom_timing, v3_outline_compact_reuse_enabled()),
            recordings,
        )
    cached = [row for row in cached if not row.get('replay_only')]
    stored = {row.get('lines_key') or row['fingerprint']: row for row in cached}
    preview_prefix = f'{silence_seconds}:'
    scoped_preview_keys = {f"{preview_prefix}{group['key']}" for group in groups} if custom_timing else set()
    previews = {row['preview_key']: row for row in cached if row.get('preview_key', '').startswith(preview_prefix)}
    unmatched_previews = {key: row for key, row in previews.items() if key not in scoped_preview_keys}
    consumed_previews = set()
    outlines, cache = [], []
    sources = None
    reuse = v3_outline_compact_reuse_enabled()
    paid_rows = outline_reuse.paid_rows(cached) if reuse else {}
    tz = await capture_timezone.outline_timezone(uid) if groups else timezone.utc
    await owner_language.pin(uid, groups)  # titles and lines in the language of the notes written from them
    for group in groups:
        await _renew_lease(uid, key, token, clock)
        if group.get('_v3_historical') or pre_pairing_quarantine.group_quarantined(
            group, recordings, quarantine_anchor
        ):
            outlines.append([dict(PLACEHOLDER_OUTLINE)])
            evidence.visited(False)
            continue
        if not on_open and (stored_outline := unopened.stored_outline(group, ownership)):
            outlines.append([stored_outline])
            evidence.visited(False)
            continue
        messages = outline.messages(group, tz, cohesion=cohesion, silence_gap=silence_gap)
        previous = outline.preceding(groups, outlines, group)
        preceding = (
            [('human', 'Preceding conversation: ' + previous['title'] + '\n' + previous['line'])] if previous else []
        )
        preview_key = f"{preview_prefix}{group['key']}" if custom_timing and not group.get('_restricted') else None
        said = messages, [] if policy_name == 'key_np' else preceding
        lines_key = context.lines_key(group, *said)
        prompt_key = outline_reuse.prompt_key(said[1]) if reuse else None
        hit = stored.get(lines_key)
        preview = previews.get(preview_key) if preview_key else None
        if preview_key and preview is None and hit is None:
            matched_key = outline.matching_preview(group, unmatched_previews)
            if matched_key is not None:
                preview = unmatched_previews.pop(matched_key)
                consumed_previews.add(matched_key)
        # Growth reuse saves the longer transcript's key but keeps the original paid line count.
        asked = group['outline_ready'] or on_open
        refresh_hit = None
        if asked and reuse and hit and group.get('finished') and outline_tail_bleed_guard_enabled():
            if 0 < (hit.get('c_lines') or 0) < len(group['lines']):
                refresh_hit, hit, preview = hit, None, None
        preview_fields = {}
        if pre_pairing_quarantine.group_quarantined(group, recordings, quarantine_anchor):
            entries = [dict(PLACEHOLDER_OUTLINE)]
            outlines.append(entries)
            evidence.visited(False)
            continue
        if reuse and not hit and preview is None and asked:
            hit = outline_reuse.reuse(group, ownership, paid_rows.get(group['key']), prompt_key, lines_key, report)
        if hit:
            entries = hit['entries']
            report['outline_cache_hits'] = report.get('outline_cache_hits', 0) + 1
            metrics.outline_reused(outline.reuse_source(hit, group, on_open))
        elif preview is not None:
            entries = outline.reuse_preview(group, preview)
            report['outline_cache_hits'] = report.get('outline_cache_hits', 0) + 1
        elif asked:
            # Paid outlines are cached before the next group. A retry can finish
            # the projection without paying for the outlines it already has.
            pass_budget.admit_expensive_work(models.OUTLINE_DEADLINE_SECONDS)
            if sources is None:
                sources = await run_blocking(db_executor, context.outline_sources, uid, groups)
            titles = outline.earlier_titles(groups, outlines)
            messages = [*messages, ('human', context.outline_block(group, sources, titles)), *preceding]
            short = planner.word_count(group['lines']) < MIN_TASK_WORDS
            with margin_attribution.observe(input_size='short_transcript' if short else 'other_transcript'):
                entries, preview_fields = await _derive_outline(
                    uid,
                    key,
                    token,
                    group,
                    messages,
                    lines_key,
                    report,
                    cohesion=cohesion,
                    silence_gap=silence_gap,
                    preview_key=preview_key,
                    flex_owner_deadline=flex_owner_deadline,
                    end_watch=end_watch,
                    tz=tz,
                    ownership=early_ownership,
                    call_labels=evidence.labels(group, lines_key, lines_key, said, on_open),
                    replay=replay,
                    save_extra=outline_reuse.saved_fields(group, lines_key, prompt_key, reuse),
                )
        else:
            # First speech is visible before either the title preview or the outline is ready.
            entries = [dict(PLACEHOLDER_OUTLINE)]
        if preview_fields.get('replay_only'):
            # Never promote a replay into a broader lines-key, growth or preview hit.
            outlines.append(entries)
            evidence.visited(False)
            continue
        evidence.visited(not hit and preview is None and asked)
        if refresh_hit and any(entry.get('_outline_failed') for entry in entries):
            # Keep the paid baseline and its preview until a refresh succeeds under the same attempt cap.
            record_fallback(
                component='conversations_v3',
                from_mode='outline_refresh',
                to_mode='stored_outline',
                reason='unavailable',
                outcome='degraded',
            )
            outlines.append(refresh_hit['entries'])
            cache.append(refresh_hit)
            continue
        outlines.append(entries)
        if hit and hit.get('settled'):
            # Keep synthetic card text out of exact-key and preview hits on later passes.
            if group['key'] in paid_rows:
                cache.append(paid_rows[group['key']])
            continue
        outline_failed = any(entry.get('_outline_failed') for entry in entries)
        if (hit or asked or preview is not None) and (not retry_failed_outlines or not outline_failed):
            if preview_key and not group['locked'] and not outline_failed:
                preview_fields = {
                    **preview_fields,
                    'preview_key': preview_key,
                    'anchors': outline.preview_anchors(group, entries),
                }
            if replay and hit and hit.get('paid_digest'):
                preview_fields['paid_digest'] = hit['paid_digest']
            if reuse and (hit or asked) and not outline_failed:
                preview_fields = {**preview_fields, **outline_reuse.row_fields(group, entries, prompt_key, hit)}
            cache.append({'fingerprint': lines_key, 'entries': entries, 'lines_key': lines_key, **preview_fields})

    partial = preserve_open_cache or _keeps_unselected_outlines(custom_timing, on_open, unlocked_page)
    if partial or not derive:
        cache = outline.with_unvisited(cached, cache, scoped_preview_keys | consumed_previews, every=partial)
    outline.separate_restricted(groups, outlines)
    return outlines, outline_replay.retain(prior_rows, cache) if replay else cache


async def _reconcile_outlines(
    uid,
    key,
    token,
    groups,
    cached,
    report,
    *,
    silence_seconds,
    silence_gap,
    cohesion,
    custom_timing,
    on_open,
    unlocked_page,
    retry_failed_outlines,
    flex_owner_deadline,
    ownership: planner.Ownership | None = None,
    owner_cuts=(),
    keep_stored=False,
    preserve_open_cache=False,
    clock=None,
    end_watch=None,
    derive=False,
    existing=None,
    recordings=None,
    quarantine_anchor=None,
):
    by_lines = outline_policy()
    early_ownership = _early_ownership(ownership, derive, existing or {}, recordings, owner_cuts, silence_gap)
    ordinary = [row for row in cached if not row.get('replay_only')]
    evidence = outline_calls.Evidence(ordinary, retry_failed_outlines, existing)
    if by_lines == 'off':
        cached = ordinary
    if by_lines != 'off':
        return await _outlines_by_lines(
            uid,
            key,
            token,
            groups,
            cached,
            report,
            policy_name=by_lines,
            silence_seconds=silence_seconds,
            silence_gap=silence_gap,
            cohesion=cohesion,
            custom_timing=custom_timing,
            on_open=on_open,
            unlocked_page=unlocked_page,
            retry_failed_outlines=retry_failed_outlines,
            preserve_open_cache=preserve_open_cache,
            evidence=evidence,
            flex_owner_deadline=flex_owner_deadline,
            clock=clock,
            end_watch=end_watch,
            derive=derive,
            recordings=recordings,
            quarantine_anchor=quarantine_anchor,
            ownership=ownership,
            early_ownership=early_ownership,
        )
    # TODO(SCA-6906, #27703): delete the rest of this function, ``_can_reuse_unpinned_outline`` and experiments
    # ``outline_keep_stored`` and ``outline_context_on_demand`` once ``key`` has served cleanly for one release.
    # It is reached only under OMI_V3_OUTLINE_POLICY=off, the kill switch.
    # Keep a bounded cache; every fingerprint is checked even for finished stretches.
    if retry_failed_outlines:
        cached = [row for row in cached if not any(entry.get('_outline_failed') for entry in row['entries'])]
    saved = {row['fingerprint']: row for row in cached}
    preview_prefix = f'{silence_seconds}:'
    scoped_preview_keys = {f"{preview_prefix}{group['key']}" for group in groups} if custom_timing else set()
    previews = {row['preview_key']: row for row in cached if row.get('preview_key', '').startswith(preview_prefix)}
    unmatched_previews = {key: row for key, row in previews.items() if key not in scoped_preview_keys}
    consumed_previews = set()
    outlines, cache = [], []
    # Experiment outline_context_on_demand: the account background (profile, bound people, the day's earlier
    # titles) is read only when a stretch needs a model call. A stored outline is first looked up by what was
    # said alone (``lines_key``); a stretch found that way keeps its outline and its stored fingerprint.
    on_demand = reliability_experiments.enabled(reliability_experiments.OUTLINE_CONTEXT_ON_DEMAND_FLAG_KEY, uid)
    by_lines = {row['lines_key']: row for row in cached if row.get('lines_key')} if on_demand else {}
    # While every stored row carries a lines key, a stretch no row matches by lines cannot match by fingerprint.
    every_row_keyed = on_demand and len(by_lines) == len(cached)
    sources = None if on_demand else await run_blocking(db_executor, context.outline_sources, uid, groups)
    tz = await capture_timezone.outline_timezone(uid) if groups else timezone.utc
    await owner_language.pin(uid, groups)  # titles and lines in the language of the notes written from them
    for group in groups:
        await _renew_lease(uid, key, token, clock)
        if group.get('_v3_historical') or pre_pairing_quarantine.group_quarantined(
            group, recordings, quarantine_anchor
        ):
            outlines.append([dict(PLACEHOLDER_OUTLINE)])
            evidence.visited(False)
            continue
        if not on_open and (stored_outline := unopened.stored_outline(group, ownership)):
            outlines.append([stored_outline])
            evidence.visited(False)
            continue
        messages = outline.messages(group, tz, cohesion=cohesion, silence_gap=silence_gap)
        previous = outline.preceding(groups, outlines, group)
        # Resume evidence is part of the cache key too.
        preceding = (
            [('human', 'Preceding conversation: ' + previous['title'] + '\n' + previous['line'])] if previous else []
        )
        preview_key = f"{preview_prefix}{group['key']}" if custom_timing and not group.get('_restricted') else None
        said, lines_key = (messages, preceding), context.lines_key(group, messages, preceding) if on_demand else None
        hit = by_lines.get(lines_key) if on_demand else None
        fingerprint = hit['fingerprint'] if hit else None
        if hit is None and not (every_row_keyed and not (group['outline_ready'] or on_open or preview_key)):
            if sources is None:
                sources = await run_blocking(db_executor, context.outline_sources, uid, groups)
            titles = outline.earlier_titles(groups, outlines)
            messages = [*messages, ('human', context.outline_block(group, sources, titles)), *preceding]
            fingerprint = context.cache_key(group, messages)
            hit = saved.get(fingerprint)
            language = group.get(outline.OUTLINE_LANGUAGE)
            if hit is None and ownership is not None and language and _can_reuse_unpinned_outline(group, ownership):
                role, prompt = messages[0]
                unpinned = [(role, prompt.removesuffix('\n' + outline.language_rule(language))), *messages[1:]]
                old = saved.get(context.cache_key(group, unpinned))
                if old and not old.get('preview_key') and not any(e.get('_outline_failed') for e in old['entries']):
                    # Keep the entries and preceding context intact, and cache under the current keys.
                    hit = old
        preview = previews.get(preview_key) if preview_key else None
        if preview_key and preview is None and hit is None:
            matched_key = outline.matching_preview(group, unmatched_previews)
            if matched_key is not None:
                preview = unmatched_previews.pop(matched_key)
                consumed_previews.add(matched_key)
        preview_fields = {}
        if hit:
            entries = hit['entries']
            report['outline_cache_hits'] = report.get('outline_cache_hits', 0) + 1
            metrics.outline_reused(outline.reuse_source(hit, group, on_open))
        elif preview is not None:
            entries = outline.reuse_preview(group, preview)
            report['outline_cache_hits'] = report.get('outline_cache_hits', 0) + 1
        elif group['outline_ready'] or on_open:
            # Paid outlines are cached before the next group. A retry can finish
            # the projection without paying for the outlines it already has.
            pass_budget.admit_expensive_work(models.OUTLINE_DEADLINE_SECONDS)
            short = planner.word_count(group['lines']) < MIN_TASK_WORDS
            with margin_attribution.observe(input_size='short_transcript' if short else 'other_transcript'):
                entries, preview_fields = await _derive_outline(
                    uid,
                    key,
                    token,
                    group,
                    messages,
                    fingerprint,
                    report,
                    cohesion=cohesion,
                    silence_gap=silence_gap,
                    preview_key=preview_key,
                    flex_owner_deadline=flex_owner_deadline,
                    end_watch=end_watch,
                    tz=tz,
                    ownership=early_ownership,
                    call_labels=evidence.labels(group, fingerprint, lines_key, said, on_open),
                )
        else:
            # First speech is visible before either the title preview or the outline is ready.
            entries = [
                {
                    'first_line': 1,
                    'title': '',
                    'line': '',
                    'kind': 'conversation',
                    'people': [],
                    'sections': [],
                    'emoji': '💬',
                }
            ]
        evidence.visited(not hit and preview is None and (group['outline_ready'] or on_open))
        outlines.append(entries)
        outline_failed = any(entry.get('_outline_failed') for entry in entries)
        if (group['outline_ready'] or on_open or preview is not None) and (
            not retry_failed_outlines or not outline_failed
        ):
            if preview_key and not group['locked'] and not outline_failed:
                preview_fields = {'preview_key': preview_key, 'anchors': outline.preview_anchors(group, entries)}
            keyed = {'lines_key': lines_key} if on_demand else {}
            cache.append({'fingerprint': fingerprint, 'entries': entries, **keyed, **preview_fields})

    partial = preserve_open_cache or _keeps_unselected_outlines(custom_timing, on_open, unlocked_page)
    if partial or keep_stored:
        cache = outline.with_unvisited(cached, cache, scoped_preview_keys | consumed_previews, every=partial)
    outline.separate_restricted(groups, outlines)
    return outlines, cache


async def _after_projection(
    uid,
    key,
    token,
    groups,
    recordings,
    rows,
    existing,
    *,
    derive,
    on_open,
    moved,
    custom_timing,
    silence_gap,
    lock_delay,
    now,
):
    wakes = wake_coalesce.OrdinaryWakes(derive)  # SCA-6050 C2: only the earliest ordinary wake is created
    if moved:
        # Live speech arrived during the pass: the snapshot's windows are committed and the moved
        # recordings stay owed. Wake the owner at the next minute instead of an immediate re-pass,
        # which would race the same live recording again.
        metrics.safe_metric(lambda: metrics.RACES.labels('source_moved').inc())
        at = datetime.now(timezone.utc) + RACE_RETRY
        await wakes.add(at, partial(enqueue, uid, source='self_race', at=at))
    for group in groups if not derive else ():
        if not (group['locked'] if custom_timing else group['finished']):
            # A different minute than the currently executing task avoids
            # Cloud Tasks' completed-name dedupe swallowing the continuation.
            delay = lock_delay if group['outline_ready'] else min(silence_gap, lock_delay)
            settle_from = group.get('settle_from', group['end'])
            at = max(settle_from + delay, now + timedelta(minutes=1))
            await wakes.add(at, partial(enqueue, uid, source='self_group', at=at))
    holds = [r[outline.HOLD_UNTIL] for r in recordings.values() if r.get(outline.HOLD_UNTIL) is not None]
    if holds and not derive:
        # A held manual-end cut applies when its wait ends, even if no transcript lands.
        metrics.safe_metric(lambda: metrics.FINISH_HELD.inc())
        at = max(min(holds), now + timedelta(minutes=1))
        await wakes.add(at, partial(enqueue, uid, source='self_hold', at=at))
    settling = [r[outline.SETTLE_UNTIL] for r in recordings.values() if r.get(outline.SETTLE_UNTIL) is not None]
    unscheduled = False  # a settlement wake that could not be created: the pass reports more work
    dues = []  # settlement deadlines given their own task
    if settling and not derive:
        # An older stretch left out while its speech settles is planned when its wait ends.
        metrics.safe_metric(lambda: metrics.settle_older().inc())
        # Each held row keeps its own wake, whichever page later loads it (a one-source wake may load another).
        dues = sorted({due for due in settling if due > now}) + ([now + RACE_RETRY] if min(settling) <= now else [])
        # Held past its deadline (an unloaded pending sibling): look again in a minute, under the settlement
        # wake's own name, retried while the builder is busy.
        for due in dues:
            unscheduled |= not await _wake_settlement(uid, due)
    first_due = min(dues) if dues and settle_older_enabled(uid) else None  # off: no settlement task exists
    await wakes.create_earliest(first_due, unscheduled)
    metrics.observe_projection_rows(rows, existing, now)
    if not derive and live_title_enabled():
        for row in rows:
            wake = (row.get(policy.EARLY_NAME) or {}).get('wake')
            if wake and policy.live_title_candidate(row):
                await _wake_early_name(uid, row['id'], wake)
    return unscheduled


async def _wake_early_name(uid, cid, wake):
    # The stored wake names the task. If this pass dies first, its own redelivery plans the same open row and
    # submits the same name. If the queue refuses twice, the next pass does. The builder never waits for it.
    for last in (False, True):
        try:
            return await run_blocking(db_executor, triggers.enqueue_early_name, uid, cid, wake)
        except Exception:
            if last:
                metrics.safe_metric(lambda: metrics.EARLY_NAME_TASKS.labels('enqueue_failed').inc())
            else:
                await asyncio.sleep(0.2)


SETTLEMENT_WAKE_ATTEMPTS = 3


async def _wake_settlement(uid, at):
    """Create the settlement wake at ``at`` (idempotent by name), with a short backoff; False if it never was."""
    failure = 'none'
    for attempt in range(SETTLEMENT_WAKE_ATTEMPTS):
        try:
            await run_blocking(db_executor, enqueue, uid, source='self_settle', at=at, settlement=True)
            return True
        except Exception as error:
            failure = type(error).__name__
            if attempt + 1 < SETTLEMENT_WAKE_ATTEMPTS:
                await asyncio.sleep(0.2 * 2**attempt)
    logger.warning('event=v3_settle_wake outcome=enqueue_failed exception_type=%s', failure)
    record_fallback(
        component='other', from_mode='dispatch', to_mode='none', reason='enqueue_failed', outcome='degraded'
    )
    return False


async def _plan_projection(
    uid,
    groups,
    outlines,
    recordings,
    existing,
    unavailable,
    *,
    derive,
    live,
    on_open,
    conversation_id,
    custom_timing,
    refine_locked,
    cohesion,
    silence_gap,
    owner_cuts,
    now,
    lock_delay,
    run_id,
    first_open_gating,
    recover_failed_outline=False,
    explicit_open=False,
    ownership: planner.Ownership | None = None,
    quarantine_anchor=None,
):
    preferred = conversation_id if on_open and custom_timing else None
    revoked_native_ids = {
        cid for cid, row in existing.items() if not derive and _revoked_native_window(row, recordings)
    }
    settled_ids = {cid for cid, row in existing.items() if row.get(policy.NATIVE_MANUAL_SETTLED)}
    immutable = {cid: row for cid, row in existing.items() if cid not in revoked_native_ids and cid not in settled_ids}
    # One ownership index per plan (adoption can add rows before a replan), shared by the
    # two-hour cap and both projections below.
    if ownership is None:
        ownership = planner.Ownership(immutable, recordings, cuts=owner_cuts, silence_gap=silence_gap)
    multipart = (
        not derive
        and multipart_transcript_write_enabled(uid)
        and not any(multipart_backfill_bound(row) for row in existing.values())
        and not any(multipart_backfill_bound(row) for row in recordings.values())
    )
    size_cap = transcript_size_cap_enabled() and not multipart
    # Locked rows whose evidence choice this attempt (``chose``) or an earlier one (``plain``) failed the hard limits:
    # their late turns outside the claims then go to visible continuations instead.
    chose, plain = set(), set()
    # Closed cards that do not fit however they are rebuilt (v3/full_card), and those this plan left as stored.
    full, left = set(), set()

    async def plan(budgets=None, cuts=None):
        proposed = planner.windows(
            groups,
            outlines,
            cohesion=cohesion,
            silence_gap=silence_gap,
            defer_topic_lock=custom_timing,
            ownership=ownership,
            budgets=budgets,
            cuts=cuts,
            size_cap=False if multipart else None,
        )
        merge = refinement.candidate(proposed, immutable, recordings) if refine_locked else None
        if merge and await run_blocking(db_executor, store.merge_donors_have_tasks, uid, merge[1]['_v3_absorbed']):
            merge = None
        reserved = set()
        candidates = proposed
        if merge is not None:
            index, merged = merge
            reserved = {merged['id'], *merged['_v3_absorbed']}
            candidates = proposed[:index] + proposed[index + 1 :]
        hold = cuts[2] if cuts else ()
        absorb = not derive and not budgets  # late speech joins a published card only on an uncut plan
        preserve = partial(
            planner.preserve_finished_windows,
            protect_provisional=custom_timing,
            ownership=ownership,
            held=hold,
            absorb_late=absorb,
            now=now,
        )
        windows = preserve(candidates, immutable, recordings)
        if reserved.intersection(window.get('existing_id') for window in windows):
            merge = None
            reserved.clear()
            windows = preserve(proposed, immutable, recordings)
        return windows, merge, reserved

    async def build(windows, merge, reserved, effects=None):
        async def effect(fn, *args):
            # A plan the size check may replace defers its side effects until its rows are the ones committed.
            if effects is None:
                await run_blocking(db_executor, fn, *args)
            else:
                effects.append(partial(fn, *args))

        # A retained finished conversation owns its id by claim evidence; a fresh window that sorts
        # before it (late speech overlapping its start) must not time-match the same id. Two planned
        # rows with one id each re-add the source's held claims, doubling them every pass until the
        # recording outgrows Firestore's 1 MiB document limit (document_too_large).
        rows = []
        used = (
            reserved
            | settled_ids
            | unavailable.keys()
            | {window['existing_id'] for window in windows if window.get('existing_id')}
        )
        used.update(
            row['id'] for row in existing.values() if row.get('v3_refined') and row.get('v3_claims_transferred_to')
        )
        locked_ids = (
            {row['id'] for row in existing.values() if not planner.is_unlocked(row) and not row.get('deleted')}
            if custom_timing
            else set()
        ) - revoked_native_ids
        taken = set()
        allocated = {}
        planned = {}  # this pass's rows by id, for continuations' owners
        await run_blocking(db_executor, visibility.hydrate_recognition, uid, recordings, windows)
        for window in windows:
            # An affirmative transcription failure is terminal even before the silence deadline.
            transcription_failed = any(
                policy.transcription_failed(recordings[line['conversation_id']]) for line in window['lines']
            )
            if transcription_failed:
                window['finished'] = True
            # A preview cannot take over a locked card by time matching alone.
            deferred_lock = (
                custom_timing
                and not transcription_failed
                and (not window['finished'] or window.get('_defer_lock', False))
            )
            excluded = used | locked_ids if deferred_lock else used
            prior = existing.get(window.get('existing_id')) or (
                None
                if window.get(locked_append.CONTINUATION_FIELD)
                else _match(window, existing, excluded, preferred=preferred)
            )
            if live and window.get('_outline_failed') and not (prior or {}).get('_v3_protected'):
                # A repair never replaces windows with the fallback outline's failed tiles; retry later.
                raise Conflict('rederive_live_outline_failed')
            if prior:
                used.add(prior['id'])
            opening = on_open and prior and prior['id'] == conversation_id and custom_timing
            if opening:
                window['finished'] = True
                deferred_lock = False
            if deferred_lock:
                window['_title_preview'] = True
            revoked_native = bool(prior and prior['id'] in revoked_native_ids)
            # A manual window that never produced notes may still be open by the natural clock.
            current_window = {**prior, 'status': 'in_progress'} if prior and revoked_native else prior
            row = planner.build(
                uid,
                window,
                recordings,
                current_window,
                allocated=allocated,
                **(
                    {'quarantine_anchor': quarantine_anchor, 'quarantine_now': now}
                    if quarantine_anchor is not None
                    else {}
                ),
            )
            # A continuation the hard limits required shows on Home as its owner does (main appended there).
            locked_append.shown_as_owner(row, window, planned, existing)
            inline_voice_links = multipart and any(
                'recurring_voice_id' in segment for segment in row['transcript_segments']
            )
            if prior and prior['id'] in full:
                feeding, rest = full_card.split(window, prior, row, recordings)
                if full_card.may_hold(feeding, recordings, existing, windows):
                    for rid in feeding:  # it stays owed, and the commit puts it on the size hold list
                        recordings[rid].update({store.SIZE_HELD: True, store.HOLD_OWED: True})
                    windows.extend(locked_append.continuations(window, rest, owner=prior))
                    for rid, recording in recordings.items():
                        allocated.setdefault(rid, []).extend(
                            (claim['start'], claim['end'])
                            for claim in recording.get('claims') or ()
                            if claim['conversation_id'] == prior['id']
                        )
                    left.add(prior['id'])
                    continue  # unwritten, the stored card and its claims stay exactly as they are
                full_card.refuse(feeding, recordings)
            if (
                (size_cap or inline_voice_links)
                and prior
                and not planner.is_unlocked(prior)
                and not prior.get('deleted')
                and not revoked_native
            ):
                # A locked row that late speech would grow past Firestore's hard limits, or make lose speaker
                # evidence, keeps what it published plus the new turns inside its own claimed audio (only it can
                # play them; past full-evidence capacity the codec's compact timing keeps their placements). The
                # rest goes to continuation rows (v3/locked_append), except, when only evidence overflows, speech
                # Home would hide on its own: it stays on the visible row (each line with its own placement where that
                # costs no other). If even that is
                # past a hard limit the row grows as on main and the pass parks. Any row that stores intact appends
                # as main.
                held, late = locked_append.split(window, prior)
                excess = late and await run_blocking(db_executor, locked_append.overflows, uid, row, prior)
                if excess:
                    inside, rest = locked_append.claimed(late, recordings, prior['id'])
                    choosing = excess == 'evidence' and prior['id'] not in plain
                    routed = locked_append.continuations(window, rest, owner=None if choosing else prior)
                    short = []
                    for part in list(routed) if choosing else ():
                        if planner.build(
                            uid,
                            part,
                            recordings,
                            None,
                            allocated=allocated,
                            **(
                                {'quarantine_anchor': quarantine_anchor, 'quarantine_now': now}
                                if quarantine_anchor is not None
                                else {}
                            ),
                        )['home_hidden']:
                            routed.remove(part)
                            short.extend(part['lines'])

                    keep = {id(line): line for line in held + inside}
                    keep.update((id(line), locked_append.unplaced(line)) for line in short)
                    lines = [keep[id(line)] for line in window['lines'] if id(line) in keep]
                    kept = {**window, 'lines': lines}
                    kept_row = (
                        planner.build(
                            uid,
                            kept,
                            recordings,
                            current_window,
                            allocated=allocated,
                            **(
                                {'quarantine_anchor': quarantine_anchor, 'quarantine_now': now}
                                if quarantine_anchor is not None
                                else {}
                            ),
                        )
                        if lines
                        else None
                    )
                    if kept_row is not None and short:
                        # Each line's own placement where the storage's capacity rules keep it at no cost to the row's.
                        locked_append.place(
                            kept_row, {line['segment'].get('id'): locked_append.evidence(line) for line in short}
                        )
                    # Only evidence overflowing: the kept row is part of the grown one, so within the hard limits.
                    if (
                        kept_row is None
                        or choosing
                        or await run_blocking(db_executor, locked_append.storable, uid, kept_row, prior)
                    ):
                        windows.extend(routed)
                        if kept_row is None:
                            continue  # unwritten, the stored row and its claims stay exactly as they are
                        window, row = kept, kept_row
                        if choosing:
                            chose.add(row['id'])  # unprobed: the commit's own check decides (size_check.check)
            if owner_cuts and row.get('manual_end') and not row.get(planner.CUT_FIELD):
                # Experiment end_open_conversation: remember the End that closed this conversation, so
                # speech recorded before it that lands later still belongs here (planner.Ownership).
                # Off there are no owner cuts and the field is never written.
                closed_by = planner.ending_cut(window['lines'], row['finished_at'], owner_cuts, silence_gap)
                if closed_by is not None:
                    row[planner.CUT_FIELD] = closed_by
            if row.get('tile_state') == 'live' and reliability_experiments.any_enabled(
                uid, 'end_button_by_device', 'instant_live_text', 'vendor_recognizer_on_opened_app'
            ):
                # Experiments end_button_by_device, instant_live_text and vendor_recognizer_on_opened_app:
                # an open conversation names the app install behind its latest speech. With all off the
                # field is never written.
                capture_device.stamp(row, window['lines'], recordings)
            if opening and prior and planner.is_unlocked(prior):
                row['v3_open_locked'] = True
            row.pop('v3_unlocked', None)
            if deferred_lock:
                row['v3_unlocked'] = True
                lock_end = window.get('_lock_end', row['finished_at'])
                row['_v3_preview_due_at'] = max(lock_end + lock_delay, now + RACE_RETRY)
            published_ids = window.get('_published_ids', ())
            if not prior and (row['id'] in excluded | taken or row['id'] in published_ids):
                first = window['lines'][0]['conversation_id']
                seed = f"v3:{uid}:{row['started_at'].isoformat()}:{first}"
                blocked_ids = excluded | taken | set(published_ids)
                # Preserve the recording-qualified ID when free. Same-clock windows can also
                # share a recording, so probe deterministic suffixes in planner order.
                identifier = str(uuid5(NAMESPACE_URL, seed))
                suffix = 0
                while identifier in blocked_ids:
                    suffix += 1
                    identifier = str(uuid5(NAMESPACE_URL, f'{seed}:{suffix}'))
                row['id'] = identifier
            taken.add(row['id'])
            if window.get(planner.STRETCH_FIELD) is not None:
                row[planner.STRETCH_FIELD] = window[planner.STRETCH_FIELD]
            contributing = _backfill_runs(window, recordings)
            if derive and len(contributing) > 1:
                # Undo is scoped to one run; a re-derive never merges rows that different runs own.
                raise Conflict('rederive_mixed_runs')
            run = contributing[0] if contributing else None
            if derive or run:
                # Historical windows never fan out (policy.created_eligible) and take no derived
                # effects; a live pass over an interrupted backfill's donors keeps the stamp.
                row['backfilled'] = True
                if run:
                    row['v3_backfill_run'] = run
            if live:
                row['v3_rederive_live_run'] = run_id
            if prior and prior.get('deleted'):
                continue
            before = planner.word_count((prior or {}).get('transcript_segments') or [])
            after = planner.word_count(row['transcript_segments'])
            new_words = max(0, after - before)
            # Experiment live_words_cascade: the summary of a conversation a user End closed may already
            # have read its last words from the phone's live tail. Stored words landing afterwards are
            # first taken to be that same speech, so the rewrite rule below sees only what goes beyond
            # it. Off, or with no such credit on the conversation, the count is unchanged.
            unseen_words, tail_credit = live_tail.rewrite_words(prior, row, new_words, uid)
            # Experiment end_open_conversation: a conversation written from its End's live words alone
            # (end_record) gets its first stored speech. Schedule notes without spending the late
            # rewrite, including when replacing a legacy summary based on the live tail alone.
            tail_only = end_record.first_stored_words(prior, before, new_words)
            if tail_only:
                unseen_words = new_words
            if row.get(policy.END_RECORD) and after:
                row[policy.END_RECORD] = False
            # Once stored speech covers the expected live words, schedule the final pass and clear its
            # timing evidence. The last time chunk can land before the middle of the conversation.
            complete = bool(prior and not prior.get('deleted') and end_record.caught_up(prior, row))
            if complete:
                row[policy.END_WORDS_UNTIL] = None
                row[policy.END_WORD_TIMES] = None
            if prior and prior.get(live_tail.CREDIT_FIELD) and tail_credit != prior[live_tail.CREDIT_FIELD]:
                row[live_tail.CREDIT_FIELD] = tail_credit
                # A summary pass still running read these words as tail: mark the landing, so its
                # settle stands instead of writing the notes again. A landing with unseen words drops
                # the mark, and that pass's settle fails as it always did.
                live_tail.mark_absorbed(row, prior, unseen_words)
                if tail_credit <= live_tail.SPENT_CREDIT:
                    # Batch has landed the tail's speech: its words are no longer needed with the End.
                    await effect(live_tail.forget, uid, prior.get(planner.CUT_FIELD))
                logger.info(
                    'event=v3_live_tail outcome=credit new_words=%d unseen_words=%d credit_left=%d',
                    new_words,
                    unseen_words,
                    tail_credit,
                )
            ended = window['finished'] and not deferred_lock
            if revoked_native:
                # The natural window, not the stale summary attempt, now owns scheduling.
                row['v3_process_pending'] = False
            was_ended = prior and not planner.is_unlocked(prior) and not revoked_native
            visibility_receipt = row.get(policy.NATIVE_MANUAL_NOTES_VISIBILITY)
            recovered_native_notes = bool(
                visibility_receipt
                and prior
                and prior.get('v3_process_pending')
                and not prior.get('v3_notes_written')
                and not row.get(policy.NATIVE_MANUAL_BINDING)
            )
            if recovered_native_notes and visibility_receipt is not None:
                # The output committed while the proof was valid. Releasing its stale work
                # must not trigger a second model call because settlement was interrupted.
                row.update(
                    v3_notes_written=True,
                    v3_process_pending=False,
                    summary_covers_through=visibility_receipt['finished_at'],
                )
            promoted = bool(
                prior
                and not row.get('home_hidden')
                and (
                    row.get('manual_end')
                    and not prior.get('manual_end')
                    and not (window.get('native_manual_end') and prior.get('v3_notes_written'))
                    or prior.get('kind') == 'background'
                    and row['kind'] == 'conversation'
                )
            )
            if promoted and custom_timing and prior:
                covers = prior.get('summary_covers_through')
                if covers and covers >= row['finished_at']:
                    promoted = False
            if promoted:
                row['summary_covers_through'] = None
            checkpoint_cut = row.get('end_checkpoint_at')
            if row.get('manual_end') and not checkpoint_cut:
                for rid in row.get('v3_recording_ids', ()):
                    cut = (recordings.get(rid) or {}).get('end_checkpoint_at')
                    if cut and (row.get(planner.CUT_FIELD) in (None, cut)):
                        row['end_checkpoint_at'] = checkpoint_cut = cut
                        break
            tail_rewrite = bool(
                was_ended
                and checkpoint_cut
                and end_checkpoint.enabled()
                and (
                    end_checkpoint.pre_end_words(row, checkpoint_cut)
                    - end_checkpoint.pre_end_words(prior, checkpoint_cut)
                )
            )
            retitled = bool(was_ended and retitle.unlock_stale(prior, row, before, before + new_words, now))
            rewrite = tail_rewrite or bool(
                prior is not None
                and was_ended
                and (
                    retitled
                    or tail_only
                    or complete
                    or not custom_timing
                    and late_absorb.late_rewrite(**late_absorb.rewrite_inputs(prior, before, unseen_words), now=now)
                )
            )
            if rewrite:
                # The old summary no longer covers the window, or the covered-summary guard spends the rewrite on it.
                row['summary_covers_through'] = None
            outline_recovered = (
                (first_open_gating or recover_failed_outline)
                and on_open
                and prior
                and prior.get('v3_process_failure_reason') == 'outline'
                and not window.get('_outline_failed')
            )
            # A continuation, linked or (owner gone) marked by the End receipt it keeps, with no End of its own.
            companion = row.get(planner.HOME_OWNER_FIELD) or planner.HOME_CUT_FIELD in row
            companion_recovered = bool(outline_recovered and companion and not row.get('manual_end'))
            if companion_recovered:
                # Its speech ends with the End its owner holds or held: the recovered failure clears without adding a
                # processing obligation for that End.
                row.update(v3_process_failed=False, v3_process_failure_reason=None, summary_retryable=False)
                outline_recovered = False
            needs_processing = (
                not was_ended
                or rewrite
                or promoted
                or outline_recovered
                or (prior or {}).get('tile_state') == 'transcribing'
            )
            keep_prior_status = (
                not needs_processing if first_open_gating else not (rewrite or promoted or outline_recovered)
            )
            if prior is not None and was_ended and keep_prior_status:
                row['status'] = prior['status']
                done = recovered_native_notes or companion_recovered
                row['tile_state'] = 'done' if done else prior.get('tile_state', 'done')
            quarantined_row = pre_pairing_quarantine.is_pre_pairing_quarantined(row)
            waiting = (
                not transcription_failed
                and not quarantined_row
                and any(policy.transcription_pending(recordings[l['conversation_id']]) for l in window['lines'])
            )
            shown = bool(prior and prior.get('home_hidden') and not row.get('home_hidden'))
            if ended and not (quarantined_row or outline_recovered) and (shown or needs_processing and not waiting):
                quiet_server.mark(row, recordings, now)
            if ended and waiting and not quarantined_row and (not recovered_native_notes or rewrite):
                row['tile_state'] = 'transcribing'
                row['v3_process_pending'] = False
                if not derive:
                    await effect(partial(enqueue, source='self_transcribing', at=now + timedelta(minutes=1)), uid)
            first_finish = not was_ended or (prior or {}).get('tile_state') == 'transcribing'
            if (
                ended
                and not quarantined_row
                and (first_finish and not waiting or quiet_late.first_owed(row, prior) or recovered_native_notes)
            ):
                quiet_late.mark(row, prior, recordings, now)
            if ended and not waiting and needs_processing and not quarantined_row:
                if outline_recovered:
                    row.update(v3_process_failed=False, v3_process_failure_reason=None, summary_retryable=False)
                # Late speech still updates the transcript after rollback. Only the explicitly opened
                # recovery target (never a neighboring card) or manual Finish can release notes here.
                opened_recovery = outline_recovered and explicit_open and row['id'] == conversation_id
                if row.get('v3_unopened') and not (opened_recovery or row.get('manual_end')):
                    unopened.defer(row)
                else:
                    row['v3_process_pending'] = True
                    if row.get('v3_unopened'):
                        row['v3_unopened'] = False
                if tail_rewrite and row['v3_process_pending']:
                    row['end_tail_rewrite'] = True
                    row['v3_process_retry_after'] = now + timedelta(seconds=10)
                    if not derive:
                        await effect(
                            partial(
                                enqueue,
                                source='self_end_tail',
                                at=row['v3_process_retry_after'],
                                wake_key=f"end-tail:{row['id']}:{int(now.timestamp())}",
                            ),
                            uid,
                        )
                else:
                    row.pop('v3_process_retry_after', None)
                uncounted = tail_only or complete
                late_absorb.count_rewrite(row, prior, counted=rewrite and not uncounted, words=before + new_words)
            if (
                (recovered_native_notes or (prior and prior.get('home_hidden')))
                and not row.get('v3_process_pending')
                and policy.created_eligible(row)
            ):
                # Recovered settlement and first visibility of already-written notes both
                # owe created fanout without another model call.
                row['v3_created_pending'] = True
            if ended and needs_processing:
                if not row.get('is_locked') and (transcription_failed or window.get('_outline_failed')):
                    row.update(
                        await run_blocking(
                            db_executor,
                            writers.failure_patch,
                            reason='transcription' if transcription_failed else 'outline',
                        )
                    )
            if derive and row.get('v3_process_pending'):
                # Same notes obligation, on the backfill's own marker: the live sweep and the live
                # queue never pick up historical notes.
                row['v3_process_pending'] = False
                row['v3_backfill_process_pending'] = True
            if historical_tier.is_historical(prior) or any(
                historical_tier.is_historical(recordings.get(rid)) for rid in row['v3_recording_ids']
            ):
                stamp_batch(row)
                row.update(
                    v3_process_pending=False,
                    v3_memory_pending=False,
                    v3_created_pending=False,
                    v3_backfill_process_pending=False,
                )
                if ended and not waiting and not transcription_failed:
                    row.update(status='completed', tile_state='done')
            if quarantined_row:
                pre_pairing_quarantine.stamp_quarantine(row, now=now, existing=prior)
                for key_name in (
                    'v3_created_pending',
                    'v3_backfill_process_pending',
                    'end_tail_rewrite',
                    'v3_process_retry_after',
                ):
                    row.pop(key_name, None)
            rows.append(row)
            planned[row['id']] = row
            for rid, claims in row['_v3_claims'].items():
                allocated.setdefault(rid, []).extend((claim['start'], claim['end']) for claim in claims)
        if merge is not None:
            rows.append(merge[1])
        if not (derive or on_open):
            rows.extend(silent_finish.rows_for_sources(uid, recordings, existing, rows))
        rows.extend(planner.unavailable_preview(row, recordings) for row in unavailable.values())
        rows = visibility.keep_settled(visibility.with_short_beside_hidden(rows, existing), existing, now)
        return retitle.mark_repeats(rows, existing)

    if not size_cap and not multipart:
        return await build(*await plan())  # the rollback: main's plan and writer, behind the commit's hard guard
    # Every row is sized with the commit codec before it is written (v3/size_check). A stretch with a row that
    # would not store is planned with main's estimate budget; a published row that fallback would cut is locked
    # at its stored extent first. An open row past a hard limit loses that and its outline protection: it is cut by
    # main's budget and its topics, as main would cut it.
    fallback, effects, rows = {}, [], []
    for attempt in range(size_check.ATTEMPTS):
        last = attempt + 1 == size_check.ATTEMPTS
        cuts = set(), set(), set()
        windows, merge, reserved = await plan(budgets=fallback, cuts=cuts)
        pins = size_check.pinned(groups, size_check.protected_cuts(groups, cuts, fallback), ownership)
        pins -= ownership.released
        if pins and not last:
            ownership.locked_ids |= pins
            continue
        effects = []
        chose.clear()
        left.clear()
        rows = await build(windows, merge, reserved, effects)
        if not (derive or on_open) and v3_unopened_delay_enabled():
            await run_blocking(db_executor, unopened.mark, uid, rows, existing, now)
        check_rows = partial(size_check.check, multipart=True) if multipart else size_check.check
        over, hard = await run_blocking(db_executor, check_rows, uid, rows, existing)
        if hard & chose and not last:
            # A reduced locked row (with any chosen evidence) passed a hard limit: route its late turns to visible
            # continuations only if the reduced row, now probed, stores; else append as main, whose measured append
            # stores. Never park on it.
            logger.info('event=v3_locked_late_append outcome=choice_over_limit rows=%d', len(hard & chose))
            plain |= hard & chose
            continue
        stuck = set()
        if not (derive or on_open or last):
            stuck = full_card.closed(hard - full - revoked_native_ids, existing)
            if stuck and not await run_blocking(db_executor, store.full_card_rule, uid):
                stuck = set()
            full |= stuck
        loose = {rid for rid in hard - ownership.released if planner.is_unlocked(existing.get(rid) or {})}
        if loose and not last:
            logger.info('event=v3_transcript_size_check outcome=recut rows=%d', len(loose))
            ownership.locked_ids -= loose
            ownership.released |= loose
            fallback.update(dict.fromkeys(over, planner.MAIN_TRANSCRIPT_BUDGET))  # cut by main's budget, with topics
            continue
        if stuck:
            continue
        if last or over <= fallback.keys():
            break
        logger.info('event=v3_transcript_size_check outcome=replan stretches=%d', len(over - fallback.keys()))
        fallback.update(dict.fromkeys(over, planner.MAIN_TRANSCRIPT_BUDGET))
    for effect in effects:
        await run_blocking(db_executor, effect)
    if left:
        held = sum(bool(recording.get(store.HOLD_OWED)) for recording in recordings.values())
        logger.info('event=v3_full_card outcome=left cards=%d held=%d', len(left), held)
        record_fallback(
            component='conversations_v3',
            from_mode='card_rewrite',
            to_mode='stored_card',
            reason='document_size_limit',
            outcome='degraded',
        )
    return rows


def _early_ownership(ownership, derive, existing, recordings, owner_cuts, silence_gap):
    # The title preference must not enable a different outline reuse policy.
    if derive or not any(row.get(policy.LIVE_TITLE_STATE) == 'published' for row in existing.values()):
        return None
    return ownership or planner.Ownership(existing, recordings, cuts=owner_cuts, silence_gap=silence_gap)


def _groups_for_open(groups, target, *, promote_outline, outline_retry):
    # An earlier open may have recovered the row before this pass acquired the lease.
    if target is None or (outline_retry and not policy.outline_recovery_target(target)):
        return []
    if promote_outline and not policy.needs_open_reconcile(target, promote_llm=True):
        return []
    ids = set(target.get('v3_recording_ids') or [])
    return [
        group
        for group in groups
        if any(line['conversation_id'] in ids for line in group['lines'])
        and group['lines'][0]['start'] <= target['finished_at']
        and group['end'] >= target['started_at']
    ]


def _resolve_quarantine_anchor(uid, recordings):
    client = store.get_firestore_client()
    return pre_pairing_quarantine.resolve_pairing_anchor(uid, recordings=recordings, firestore_client=client)


async def _builder_evidence(uid, eligible, existing, recordings, page, derive, on_open, limit):
    if not any(recording_intervals.has_sync(r) for r in eligible):
        return {}
    hydrate = store.hydrate_multipart_candidates
    select = partial(recording_intervals.builder_evidence, derive=derive, page=page, hydrate_claims=hydrate)
    copies, held = await run_blocking(db_executor, select, uid, eligible, existing, recordings)
    # A full held page can hide newer pending work. Persist its retry times so the next load reads past it.
    if held and not eligible and len(page.interval_retries) < (limit or 32):
        raise Conflict('interval_evidence_unavailable')
    if held and not on_open:
        due = min(page.interval_retries[rid] for rid in held)
        await run_blocking(db_executor, enqueue, uid, source='self_backoff', at=due, continuation='backoff')
    return copies


async def _select_outline_groups(groups, recordings, eligible, existing, conversation_id, copies):
    for group in groups:
        if any(historical_tier.is_historical(recordings.get(line['conversation_id'])) for line in group['lines']):
            group['_v3_historical'] = True
    if any(
        policy.outline_withheld(r) or recording_intervals.has_sync(r) or recording_intervals.shows_deletion(r)
        for r in eligible
    ):
        return await run_blocking(
            db_executor, outline.selected_groups, groups, recordings, copies, existing, existing.get(conversation_id)
        )
    return groups


async def _note_held_finish(uid, eligible):
    held = next((row for row in eligible if row.get(outline.HELD_TRANSCRIPTS)), None)
    if not held:
        return
    if finish_stream.enabled() and held.get(policy.NATIVE_MANUAL_STOP):
        await run_blocking(db_executor, finish_delivery.mark_route, uid, held['id'], 'held')
        return
    args = (uid, held['id'], held[outline.HOLD_UNTIL], held[outline.HELD_TRANSCRIPTS])
    await run_blocking(db_executor, finish_landing.arm, *args)


@_measure_reconcile_writes
@card_trace.timed_pass
@pass_timing.measured
async def reconcile(
    uid,
    *,
    on_open=False,
    promote_llm=False,
    outline_retry=False,
    conversation_id=None,
    derive=False,
    since=None,
    until=None,
    run_id=None,
    rederive=False,
    live=False,
    historical_timing=None,
    internal_end=False,
    background=False,
    report=None,
    lane=handoff.BACKGROUND,
    finish_landed_at: datetime | None = None,
    _pass=0,
    _seed_ceiling=None,
    _sibling_reads=None,
):
    """One builder pass. ``derive`` is one planned backfill partition ([since, until), one owner).

    ``lane`` is the queue lane the task arrived on (handoff.py). It changes nothing in the pass itself,
    only where the summaries it leaves owed are written: see ``drain_processing``.

    A derive pass applies every live planning, visibility and notes rule; it differs only in its inputs
    (legacy donors instead of v3_pending recordings), in stamping rows ``backfilled`` and in queueing notes
    on its own marker, drained by the backfill task instead of the live queue. ``live`` (with ``derive``)
    replans the owner's finished live windows from their sealed sources (rederive_store.load_live_rederive,
    rederive_plan.live_outcome); an explicit historical timing receipt opts into the serving sit-down profile.
    """
    pass_budget.set_background_continuation(False)
    pass_budget.checkpoint()
    report = {} if report is None else report
    key = store.BACKFILL_LEASE if derive else 'builder'
    blocked = None
    parked = None
    recordings = {}  # A failed load may leave no speech witness.
    moved = set()
    deferred: dict[str, datetime] = {}
    # Experiment lean_builder_pass (the live builder only): the same pass with fewer database round trips.
    # The back-off state is read inside the lease claim, that claim's copy of the lease document serves the
    # load, and the lease is renewed by age instead of before every stretch and the commit.
    lean = False
    lease_row = clock = token = None
    # One held-sibling read allowance for the whole pass: every load attempt and its batch-cap retry share it.
    sibling_reads = _sibling_reads or SiblingReads()
    settlement_unscheduled = False
    if not on_open and not derive:
        await reliability_experiments.warm(uid)
        lean = reliability_experiments.enabled(reliability_experiments.LEAN_BUILDER_PASS_FLAG_KEY, uid)
    # Experiment end_lock_priority (end_priority.py): the first pass of a user End's task waits for a held
    # lock, and a background pass steps aside for a waiting End before an outline model call.
    ends_first, end_watch = end_priority.roles(
        uid,
        lane,
        background=background,
        on_open=on_open,
        derive=derive,
        internal_end=internal_end,
        first_pass=not _pass and _seed_ceiling is None,
    )
    if lean:

        def backoff_gate(row):
            # As below: a batch-cap retry (_seed_ceiling) is already past this gate.
            until = store.backoff_of(row)[0]
            return 'backoff' if _seed_ceiling is None and until and until > datetime.now(timezone.utc) else None

        try:
            token, lease_row, refused = await end_priority.first_claim(
                uid,
                ends_first,
                lambda: run_blocking(db_executor, leases.acquire_observed, uid, key, gate=backoff_gate),
                ended=end_priority.observed_claim_ended,
            )
        except Conflict as error:
            if str(error) != 'account_deletion':
                raise
            return _record_account_deletion_blocked(report)
        parked = lease_row.get('v3_blocked_reason')
        if refused:
            metrics.RECONCILES.labels('backoff').inc()
            with suspend_committed_write_count():
                await _drain_blocked(uid, parked, lane)
            return 'backoff'
        clock = [time.monotonic()]
    elif not on_open and not derive:
        backoff, parked = await run_blocking(db_executor, store.backoff_state, uid)
        # A batch-cap retry (_seed_ceiling) belongs to a pass that already got past this gate. Its own early attempt
        # (mark_bounded_attempt) may have restored a park's future backoff, which must not stop the smaller load.
        if _seed_ceiling is None and backoff and backoff > datetime.now(timezone.utc):
            metrics.RECONCILES.labels('backoff').inc()
            # Rows earlier passes committed still owe notes while the builder is parked.
            with suspend_committed_write_count():
                await _drain_blocked(uid, parked, lane)
            return 'backoff'
    first_open_gating = v3_summary_first_open_gating_enabled()
    flex_enabled = background_outline_flex_enabled()
    if outline_retry and not flex_enabled:
        return 'stored'
    retry_failed_outlines = first_open_gating or flex_enabled
    flex_owner_deadline = (
        time.monotonic() + OUTLINE_BACKGROUND_BUDGET_SECONDS
        if background and flex_enabled and not (on_open or derive or internal_end)
        else None
    )
    promote_outline = on_open and promote_llm and flex_enabled and not derive
    promote = {'promote_llm': True} if promote_outline and not outline_retry else {}
    if not lean:
        try:
            token = await end_priority.first_claim(
                uid,
                ends_first,
                lambda: run_blocking(db_executor, leases.acquire, uid, key, **promote),
                ended=end_priority.claim_ended,
            )
        except Conflict as error:
            if str(error) != 'account_deletion':
                raise
            return _record_account_deletion_blocked(report)
    pass_timing.mark('lease')
    if token is None:
        metrics.RECONCILES.labels('busy').inc()
        return 'busy'
    primary_failed = False
    bounded_pending_limit = None
    smaller_seeds = None
    unlocked_page = unlocked_wake = None
    interval_page = UnlockedPage()
    adopt_rounds = 0
    try:
        finish_landing.observe_builder_run(finish_landed_at)
        # The reliability experiments below are read on this event loop, which answers from what was last
        # learned for the account. Learn it on a worker thread first, so a pass never misses a switch.
        await reliability_experiments.warm(uid)
        cohesion = stretch_cohesion_enabled()
        silence_seconds, lock_seconds = boundary_seconds(cohesion=cohesion and not derive)
        if historical_timing is not None:
            if (
                not (derive and live)
                or not isinstance(historical_timing, (tuple, list))
                or tuple(historical_timing) != HISTORICAL_SITDOWN_TIMING
                or boundary_seconds(cohesion=cohesion) != HISTORICAL_SITDOWN_TIMING
            ):
                raise Conflict('rederive_live_timing')
            silence_seconds, lock_seconds = HISTORICAL_SITDOWN_TIMING
        # Older-stretch settlement reads one clock taken before the pass reads its sources: a file landing on a held
        # recording during the pass moves its deadline, and a later clock would release the stale plan on the old one.
        settles_older = not (derive or on_open) and settle_older_enabled(uid)
        settle_clock: dict[str, Any] = {'settle_now': datetime.now(timezone.utc)} if settles_older else {}
        if derive and live:
            recordings, existing, cached, skipped = await run_blocking(
                db_executor, rederive_store.load_live_rederive, uid, since=since, until=until, run_id=run_id
            )
            report.update(skipped)
        elif derive:
            recordings, existing, cached = await run_blocking(
                db_executor,
                store.load_derive,
                uid,
                since=since,
                until=until,
                run_id=run_id,
                rederive=rederive,
            )
        elif not on_open and bounded_pending_enabled():
            unlocked_page = interval_page
            recordings, existing, cached, bounded_pending_limit = await _load_live_batch(
                uid,
                token,
                parked,
                unlocked_page,
                _seed_ceiling,
                sibling_reads,
                **{**settle_clock, **({'lease_row': lease_row, 'clock': clock} if lean else {})},
            )
        else:
            reuse: dict[str, Any] = {**settle_clock, **({'lease_state': lease_row, 'batch_gets': True} if lean else {})}
            if not on_open:
                reuse['interval_page'] = interval_page
            recordings, existing, cached = await run_blocking(
                db_executor,
                store.load,
                uid,
                **({'conversation_id': conversation_id} if on_open and conversation_id else {}),
                **reuse,
                lease_token=token,
            )
        pass_timing.mark('load')
        # The legacy backfill delete set must never depend on native Finish planning.
        if (
            derive
            and rederive
            and not live
            and (
                any(policy.NATIVE_MANUAL_READY in row for row in recordings.values())
                or any(
                    row.get(field)
                    for row in existing.values()
                    for field in (
                        policy.NATIVE_MANUAL_BINDING,
                        policy.NATIVE_MANUAL_NOTES_VISIBILITY,
                        policy.NATIVE_MANUAL_SETTLED,
                    )
                )
            )
        ):
            raise Conflict('backfill_native_finish_unsupported')
        if on_open and existing.get(conversation_id, {}).get(policy.NATIVE_MANUAL_SETTLED):
            return 'stored'
        now = datetime.now(timezone.utc)
        eligible = [r for r in recordings.values() if policy.builder_eligible(r)]
        copies = await _builder_evidence(
            uid, eligible, existing, recordings, interval_page, derive, on_open, bounded_pending_limit
        )
        unlocked_page = interval_page.for_commit(unlocked_page)
        if not derive and not on_open:
            # Age of the pending rows this live pass already loaded, excluding derive and on-open passes.
            metrics.safe_metric(lambda: metrics.observe_live_pending_age(eligible, now))
        custom_timing = (silence_seconds, lock_seconds) != (DEFAULT_BOUNDARY_SECONDS, DEFAULT_BOUNDARY_SECONDS)
        silence_gap, lock_delay = timedelta(seconds=silence_seconds), timedelta(seconds=lock_seconds)
        owner_cuts = []
        continuity = capture_continuity_enabled() and not derive if historical_timing is None else False
        if historical_timing is not None:
            groups = historical_stretches(eligible, now, since=since, until=until, internal_end=internal_end)
        else:
            # Experiment end_open_conversation: owner-level End instants cut the live builder's stretches.
            # Off (the baseline) this reads nothing and passes no cuts. Backfill and re-derive do not read them.
            if not derive and manual_cuts.enabled(uid):
                owner_cuts = await run_blocking(db_executor, manual_cuts.load, uid, eligible)
            groups = outline.stretches(
                eligible,
                now,
                silence_gap=silence_gap,
                lock_delay=lock_delay,
                settle_on_landing=settle_on_landing_enabled(
                    custom_timing=custom_timing, cohesion=cohesion, derive=derive
                ),
                max_window=timedelta(seconds=max_window_seconds()),
                **({'manual_cuts': owner_cuts} if owner_cuts else {}),
                # Live passes only: backfill and re-derive keep their windowing (cuts there are long settled).
                continuity=continuity,
                settle_older=settles_older,
                **settle_clock,
            )
            if settles_older and any(row.get(outline.SETTLE_LANDING_UNREADABLE) for row in eligible):
                logger.warning('event=v3_settle_older outcome=landing_unreadable')
                record_fallback(component='other', from_mode='none', to_mode='none', reason='other', outcome='degraded')
        if not (derive or on_open):
            pending_hold.keep_visible(eligible, now)
            await _note_held_finish(uid, eligible)
        if live and any(not g['finished'] or (g.get('window_cap_end') and not g['locked']) for g in groups):
            # Speech within five minutes of now is still the live builder's; refuse before any paid call.
            raise Conflict('rederive_live_open')
        if not derive:
            for group in groups:
                if group.get('window_cap_end'):
                    # Later speech can keep refreshing the same recording's landing clock.
                    # The forced boundary settles the prefix independently of that clock.
                    group['locked'] = True
        if on_open and conversation_id:
            groups = _groups_for_open(
                groups, existing.get(conversation_id), promote_outline=promote_outline, outline_retry=outline_retry
            )
            if not groups:
                return 'stored'
        if any(transcript_multipart.PRIOR_FIELD in row for row in existing.values()):
            await run_blocking(db_executor, store.hydrate_multipart_candidates, uid, existing, groups)
        pass_timing.mark('stretch')
        quarantine_anchor = (
            await run_blocking(db_executor, _resolve_quarantine_anchor, uid, recordings)
            if pre_pairing_quarantine.has_untrusted_recording(recordings)
            else None
        )
        ownership = None
        # Deferred cards need line ownership even without a locked title or with custom timing.
        reuse_locked = cohesion and not custom_timing
        if not (derive or on_open) and any(
            row.get('v3_unopened') or (reuse_locked and (row.get('title_locked') or outline_tail_bleed_guard_enabled()))
            for row in existing.values()
        ):
            ownership = planner.Ownership(
                {
                    cid: row
                    for cid, row in existing.items()
                    if not row.get(policy.NATIVE_MANUAL_SETTLED) and not _revoked_native_window(row, recordings)
                },
                recordings,
                cuts=owner_cuts,
                silence_gap=silence_gap,
            )
        selected = await _select_outline_groups(groups, recordings, eligible, existing, conversation_id, copies)
        outlines, cache = await _reconcile_outlines(
            uid,
            key,
            token,
            selected,
            cached,
            report,
            silence_seconds=silence_seconds,
            silence_gap=silence_gap,
            cohesion=cohesion,
            custom_timing=custom_timing,
            on_open=on_open,
            unlocked_page=unlocked_page,
            retry_failed_outlines=retry_failed_outlines,
            flex_owner_deadline=flex_owner_deadline,
            ownership=ownership,
            owner_cuts=owner_cuts,
            keep_stored=not derive and reliability_experiments.enabled('outline_keep_stored', uid),
            preserve_open_cache=promote_outline,
            end_watch=end_watch,
            derive=derive,
            existing=existing,
            **({'clock': clock} if lean else {}),
            recordings=recordings,
            quarantine_anchor=quarantine_anchor,
        )
        pass_timing.mark('outline')
        refine_locked = (
            custom_timing
            and not (derive or on_open)
            and not any(row.get('v3_pending') and row.get('v3_manual_end') for row in eligible)
        )

        eligible_ids = {row['id'] for row in eligible}
        unavailable = {
            row['id']: row
            for row in existing.values()
            if not (derive or on_open)
            and row.get('v3_unlocked')
            and not row.get('deleted')
            and not eligible_ids.intersection(row.get('v3_recording_ids') or ())
        }

        plan = partial(
            _plan_projection,
            uid,
            groups,
            outlines,
            recordings,
            existing,
            unavailable,
            derive=derive,
            live=live,
            on_open=on_open,
            conversation_id=conversation_id,
            custom_timing=custom_timing,
            refine_locked=refine_locked,
            cohesion=cohesion,
            silence_gap=silence_gap,
            owner_cuts=owner_cuts,
            now=now,
            lock_delay=lock_delay,
            run_id=run_id,
            first_open_gating=first_open_gating,
            recover_failed_outline=promote_outline,
            explicit_open=promote_llm,
            **({'quarantine_anchor': quarantine_anchor} if quarantine_anchor is not None else {}),
        )

        rows = await plan(ownership=ownership)
        # A planned id stored outside the loaded closure is adopted as its prior, never overwritten (adoption.py).
        # Backfill never adopts: its rows are stamped backfilled and must not move a live conversation.
        if not derive:
            batched = {'batched': True} if lean else {}
            read = partial(run_blocking, db_executor, store.adoptable, uid, **batched)
            rows, adopt_rounds = await adoption.adopt(rows, existing, read, plan)
        if not (derive or on_open):
            # Experiment end_open_conversation: an End with live words and no stored speech gets its
            # conversation written by this pass (end_record). Off, nothing is read and nothing is added.
            ends = await run_blocking(db_executor, end_record.load, uid, now)
            if ends:
                seen = {*existing, *(row['id'] for row in rows)}
                for record in end_record.rows(uid, ends, rows, existing, silence_gap=silence_gap):
                    # This pass loaded only what its own work is near. The End's conversation, or the id, may
                    # be held outside that: the store decides (end_record.free), and unknown is not free.
                    if await run_blocking(db_executor, end_record.free, uid, record, seen, silence_gap=silence_gap):
                        rows.append(record)
        planned = {row['id'] for row in rows}
        unclaimed = _exclude_unclaimed_backfill_donors(recordings, rows, rederive=rederive) if derive else []
        # The commit removes unplanned prior copies only if they have no task or memory links.
        remove = [cid for cid in existing if cid not in planned] if derive and rederive else []
        removed_ids: set[str] = set()
        retire, commit_recordings, commit_existing, priors = {}, recordings, existing, []
        # An unmatched revoked tile keeps its ID for direct links, but no longer owns speech or work.
        settle = {
            cid: {
                'status': 'completed',
                'home_hidden': True,
                'v3_derived': False,
                'v3_unlocked': False,
                'v3_process_pending': False,
                'v3_created_pending': False,
                'tile_state': 'failed',
                'summary_retryable': False,
                'summary_due_at': None,
                'manual_end': False,
                policy.NATIVE_MANUAL_BINDING: None,
                policy.NATIVE_MANUAL_SETTLED: True,
                'sync_content_revision': int(prior.get('sync_content_revision') or 0) + 1,
            }
            for cid, prior in existing.items()
            if not (derive or on_open)
            and cid not in planned
            and not prior.get('deleted')
            and _revoked_native_window(prior, recordings)
        }
        if live:
            rows, retire, touched, sources, priors, outcome = rederive_plan.live_outcome(
                rows, existing, recordings, since=since, until=until, run_id=run_id
            )
            donors = [cid for cid, patch in retire.items() if patch.get('sync_merged_into')]
            if donors and await run_blocking(db_executor, store.merge_donors_have_tasks, uid, donors):
                raise Conflict('rederive_live_donor_tasks')
            report.update(outcome)
            commit_existing = {cid: existing[cid] for cid in touched if cid in existing}
            commit_recordings = {rid: recordings[rid] for rid in sources}
        pass_timing.mark('plan')
        try:
            if live:
                # The undo ledger is durable before the commit that changes its rows.
                # A stopped attempt's copies are of rows this partition loads again (or they are gone).
                stale = sorted({*existing, *(entry['id'] for entry in priors)})
                await run_blocking(db_executor, rederive_store.drop_stale_priors, uid, run_id, stale)
                await run_blocking(db_executor, backfill_runs.save_priors, uid, run_id, priors)
            unlocked_wake = await _wake_unvisited_unlocked(uid, unlocked_page, token)
            await _renew_lease(uid, key, token, clock)
            moved = await run_blocking(
                db_executor,
                _commit,
                uid,
                token,
                commit_recordings,
                commit_existing,
                rows,
                cache[-128:],
                clear_pending=not on_open,
                remove=remove,
                removed_ids=removed_ids,
                retire=retire,
                key=key,
                bounded_pending_limit=bounded_pending_limit,
                unlocked_page=unlocked_page,
                **({'settle': settle} if settle else {}),
            )
        except Exception:
            if live:
                # Copies of rows this attempt did not write go, whatever failed; a resume records them
                # again. If this cleanup fails too, the partition stays unfinished until resume or undo.
                await run_blocking(db_executor, rederive_store.drop_unwritten_priors, uid, run_id, priors)
            raise
        pass_timing.mark('commit')
        if not derive and not on_open:
            metrics.safe_metric(lambda: _observe_first_locks(rows, existing, datetime.now(timezone.utc)))
            metrics.safe_metric(lambda: quiet_late.log_saved(rows, existing))
        if not derive and continuity:
            applied_cuts = [group['applied_manual_cut'] for group in groups if 'applied_manual_cut' in group]
            if applied_cuts:
                await run_blocking(db_executor, finish_landing.observe_release, uid, applied_cuts, recordings, now)
        if not derive and not on_open:
            # Experiment fast_end_feedback: a client waiting on an ended conversation is woken as soon as
            # it is committed with its outline, before its summary starts. Off, nothing is published.
            summary_wake.publish_committed(uid, rows, existing)
            cap_starts = {group['lines'][0]['start'] for group in groups if group['after_window_cap']}
            new_cap_starts = {row['started_at'] for row in rows if row['id'] not in existing} & cap_starts
            metrics.safe_metric(lambda: metrics.WINDOW_CAP_CUTS.inc(len(new_cap_starts)))
            metrics.safe_metric(
                lambda: _observe_settled_speech_gaps(groups, rows, existing, recordings, continuity=continuity)
            )
        report.update(
            sources=len(eligible),
            windows=len(rows),
            rows_new=sum(1 for row in rows if row['id'] not in existing),
            rows_removed=len(removed_ids),
            # A live run's loader already counted unclaimed live speech; its legacy meaning is donors.
            **({} if live else {'sources_unclaimed': len(unclaimed)}),
            notes_queued=sum(1 for row in rows if row.get('v3_backfill_process_pending')),
            home_visible=sum(1 for row in rows if not row.get('home_hidden')),
        )
        settlement_unscheduled = await _after_projection(
            uid,
            key,
            token,
            groups,
            recordings,
            rows,
            existing,
            derive=derive,
            on_open=on_open,
            moved=moved,
            custom_timing=custom_timing,
            silence_gap=silence_gap,
            lock_delay=lock_delay,
            now=now,
        )
        pass_timing.mark('after')
        metrics.safe_metric(lambda: metrics.RECONCILES.labels('committed').inc())
        deferred = preview_wakes(rows, recordings)
    except Conflict as error:
        primary_failed = True
        reason = str(error)
        if reason in RACES and not derive:
            # Nothing committed, so every pending marker is still owed. Answer the task and wake the
            # owner at the next minute: a minute name the executing task cannot already hold, shared
            # with every other wake for that minute. Without a scheduled wake, fall back to a retry.
            try:
                await run_blocking(
                    db_executor, enqueue, uid, source='self_race', at=datetime.now(timezone.utc) + RACE_RETRY
                )
            except Exception as dispatch:
                metrics.safe_metric(lambda: metrics.RECONCILES.labels('dispatch_error').inc())
                metrics.safe_metric(lambda: metrics.RECONCILES.labels('error').inc())
                metrics.safe_metric(
                    lambda: logger.warning('v3 reconcile race wake failed exception_type=%s', type(dispatch).__name__)
                )
                raise error from dispatch
            metrics.safe_metric(lambda: metrics.RECONCILES.labels('raced').inc())
            metrics.safe_metric(lambda: metrics.RACES.labels(reason).inc())
            metrics.safe_metric(lambda: logger.info('v3 reconcile raced reason=%s', reason))
            primary_failed = False
            return 'raced'
        if reason not in BLOCKED:
            metrics.safe_metric(lambda: metrics.RECONCILES.labels('error').inc())
            raise
        if reason == 'target_exists':
            # Adoption rounds that adopted a row before the commit refused (adoption.py): a count, never ids.
            error.detail = ' '.join(filter(None, (getattr(error, 'detail', ''), f'adopt_rounds={adopt_rounds}')))
        if (
            reason == 'account_deletion'
            and await run_blocking(db_executor, get_user_deletion_wipe_status, uid, fresh=True) == 'completed'
        ):
            # Queued backoff continuations can outlive the wipe. A completed account has no work to resume.
            report['blocked_reason'] = reason
            primary_failed = False
            return 'blocked'
        smaller_seeds = None if on_open or derive else _smaller_seed_ceiling(error, unlocked_page, _seed_ceiling)
        if smaller_seeds is not None:
            # The locked-closure batch cap fails before any write, and fewer seeds of either kind may fit (Codex
            # P2s on #26443). Retry down the load ladder, pending and unlocked lanes alike; park at one seed.
            metrics.safe_metric(
                lambda: logger.info(
                    'event=v3_locked_closure_batches retry pending_limit=%d unlocked_limit=%d seeds=%d',
                    *smaller_seeds,
                )
            )
            primary_failed = False
        else:
            # A deterministic conflict fails identically on every retry: answer the task (no Cloud Tasks
            # retry storm through the shared queue) and back this owner off; v3_pending stays owed.
            metrics.safe_metric(lambda: metrics.RECONCILES.labels('blocked').inc())
            metrics.safe_metric(
                lambda: logger.warning(
                    'v3 reconcile blocked reason=%s owner=%s cause=%s', reason, owner_tag(uid), redacted_cause(error)
                )
            )
            report['blocked_reason'] = reason
            await _record_park(
                uid,
                token,
                error,
                reason,
                bounded_pending_limit,
                unlocked_page,
                recordings,
                on_open=on_open,
                derive=derive,
            )
            blocked = reason
            primary_failed = False
    except BaseException as error:
        primary_failed = True
        if isinstance(error, Exception) and not isinstance(error, pass_budget.PassBudgetSpent):
            metrics.safe_metric(lambda: metrics.RECONCILES.labels('error').inc())
        raise
    finally:
        await _release_reconcile_lease(uid, key, token, primary_failed=primary_failed)
    pass_timing.mark('tail')
    if smaller_seeds is not None:
        # Nothing was written and pending is still owed; the lease is released, so the retry can take it.
        return await reconcile(
            uid,
            background=background,
            internal_end=internal_end,
            report=report,
            lane=lane,
            _pass=_pass,
            _seed_ceiling=smaller_seeds,
            _sibling_reads=sibling_reads,
        )
    if blocked is not None:
        if not derive and not on_open:
            # Windows earlier passes (or earlier batches) committed still owe their notes.
            with suspend_committed_write_count():
                await _drain_blocked(uid, blocked, lane)
            await _wake_after_backoff(uid, unlocked_page, token)
        return 'blocked'
    await _wake_unvisited_unlocked(uid, unlocked_page, token, unlocked_wake)
    if on_open:
        await run_blocking(
            db_executor, enqueue, uid, source='on_open', at=datetime.now(timezone.utc) + timedelta(minutes=1)
        )
        return 'committed'
    if derive:
        # The backfill task drains its own notes marker within its deadline.
        return 'committed'
    with suspend_committed_write_count():
        await drain_processing(uid, **({'lane': lane} if lane != handoff.BACKGROUND else {}))
    pass_timing.mark('summaries')
    if moved:
        return 'committed'
    skip = {*deferred, *interval_page.quarantined, *interval_page.interval_retries}
    pending = (
        await run_blocking(db_executor, has_pending, uid, skip)
        if skip
        else await run_blocking(db_executor, has_pending, uid)
    )
    # A held row whose settlement wake could not be created keeps the chain going until a pass creates it.
    pending = pending or settlement_unscheduled
    pass_timing.mark('tail')
    if pending and _pass < 2:
        return await reconcile(uid, background=background, lane=lane, _pass=_pass + 1)
    if pending:
        await run_blocking(
            db_executor, enqueue, uid, source='self_tail', at=datetime.now(timezone.utc) + timedelta(minutes=1)
        )
    return 'committed'


def _observe_first_locks(rows, existing, committed_at):
    # C1 hashes source recordings. A derived window can span several sources. Never
    # assign a mixed window to one arm or count a replay of an already locked row.
    for row in rows:
        prior = existing.get(row['id'])
        if row.get('backfilled') or planner.is_unlocked(row) or (prior and not planner.is_unlocked(prior)):
            continue
        cohorts = {wake_coalesce_cohort(cid) for cid in row.get('v3_recording_ids') or ()}
        if len(cohorts) == 1 and None not in cohorts:
            wake_attribution.first_lock(cohorts.pop(), row.get('finished_at'), committed_at)


def _observe_settled_speech_gaps(groups, rows, existing, recordings, *, continuity):
    # A stretch can produce several topic/size windows plus continuations routed after them, so no
    # single row stands for it. It settles in the pass where every planned window is locked and at
    # least one of its stored rows was still open (or none was stored yet). A replan, replay or late
    # append to an already settled stretch finds every stored row locked and observes nothing.
    by_stretch = {}
    for row in rows:
        if planner.STRETCH_FIELD in row:
            by_stretch.setdefault(row[planner.STRETCH_FIELD], []).append(row)
    for group in groups:
        own = by_stretch.get(planner.stretch_key(group))
        if not group['finished'] or not own:
            continue
        if any(row.get('backfilled') or planner.is_unlocked(row) for row in own):
            continue
        priors = [existing[row['id']] for row in own if existing.get(row['id']) is not None]
        if priors and not any(planner.is_unlocked(prior) for prior in priors):
            continue
        metrics.observe_speech_gaps(outline.speech_gaps(group['lines'], recordings, continuity=continuity))


def _commit(
    uid,
    token,
    recordings,
    existing,
    rows,
    cache,
    *,
    clear_pending=True,
    remove=(),
    removed_ids=None,
    retire=None,
    settle=None,
    key='builder',
    bounded_pending_limit=None,
    unlocked_page=None,
):
    from google.api_core.exceptions import InvalidArgument

    from utils.conversations import lifecycle

    try:
        return lifecycle.commit_v3_projection(
            uid,
            token,
            recordings,
            existing,
            rows,
            cache,
            clear_pending=clear_pending,
            remove=remove,
            removed_ids=removed_ids,
            retire=retire,
            key=key,
            **({'settle': settle} if settle else {}),
            **({'bounded_pending_limit': bounded_pending_limit} if bounded_pending_limit is not None else {}),
            **({'unlocked_page': unlocked_page} if unlocked_page is not None else {}),
        )
    except InvalidArgument as error:
        # A document over Firestore's 1 MiB limit, or a commit request over its payload limit, fails the
        # same way on every retry; park the owner instead of cycling the shared queue with 500s.
        kind = firestore_size_limit(error)
        if kind == 'document':
            conflict = Conflict('document_too_large')
            # What the rejected commit wrote, for the size quarantine's attribution.
            conflict.size_commit = (recordings, existing, rows)
            conflict.detail = _size_detail(error, recordings, existing, rows)
            raise conflict from error
        if kind == 'request':
            raise Conflict('request_too_large') from error
        raise


async def _process_leased(uid, row, token, lane=handoff.BACKGROUND):
    args = (uid, row, token) if lane == handoff.BACKGROUND else (uid, row, token, lane)
    worker = asyncio.create_task(run_blocking(postprocess_executor, _process, *args))
    keeper = asyncio.create_task(renew_until_done(uid, 'summary-' + row['id'], token, worker))
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        await asyncio.shield(worker)
        raise
    finally:
        await keeper


async def summarise(uid, cid, lane=handoff.BACKGROUND):
    """The summary stage: write one conversation's owed summary under its lease.

    Every way a summary is written for an owed row comes through here, in the task that grouped the
    account or in a task of its own. Returns ``busy`` when another worker holds the conversation (its
    lease was not taken and nothing was done), ``raced`` when the lease was lost mid-pass and the owner
    was woken again, ``deferred`` when the pass could not begin now and the summary is still owed,
    ``memory_owed`` when the pass settled and left memory extraction owed on the row, else ``done``; a
    row that owes nothing is done.
    """
    pass_budget.checkpoint()
    key = 'summary-' + cid
    try:
        token = await run_blocking(db_executor, leases.acquire, uid, key)
    except Conflict as error:
        if str(error) != 'account_deletion':
            raise
        return 'blocked'
    if token is None:
        return 'busy'
    primary_failed = False
    result = None
    try:
        # The pending scan can precede a foreground write that releases
        # this lease. Use its latest input and coverage to reuse the notes
        # while still running the remaining processing and derived effects.
        current = await run_blocking(db_executor, _load_processing_row, uid, cid)
        if current and current.get('v3_process_pending') and not policy.awaiting_end_transcript(current):
            if sweep_delivery.get() and not await run_blocking(
                db_executor, writers.prepare_sweep_summary, uid, cid, current, datetime.now(timezone.utc)
            ):
                return 'done'
            pass_budget.admit_expensive_work(models.SUMMARY_REQUEST_TIMEOUT_SECONDS)
            lane_args = {'lane': lane} if lane != handoff.BACKGROUND else {}
            result = await _process_leased(uid, current, token, **lane_args)
            if result not in (NOT_BEGUN, DELETION_WAIT):
                pass_budget.settled()
    except FinalizationOwnedElsewhere:
        return 'done'
    except Conflict as error:
        if str(error) == 'account_deletion':
            return 'blocked'
        if str(error) != 'lease_lost':
            primary_failed = True
            raise
        try:
            await run_blocking(
                db_executor, enqueue, uid, source='self_race', at=datetime.now(timezone.utc) + RACE_RETRY
            )
        except BaseException:
            primary_failed = True
            raise
        return 'raced'
    except BaseException:
        primary_failed = True
        raise
    finally:
        await _release_reconcile_lease(uid, key, token, primary_failed=primary_failed)
    return 'memory_owed' if result is True else 'deferred' if result in (NOT_BEGUN, DELETION_WAIT) else 'done'


async def drain_processing(uid, lane=handoff.BACKGROUND):
    """Start the summary stage for every conversation of the owner that owes one.

    Where each starts is the hand-off's decision (handoff.py): in this task, as before the stages were
    split, or as a task of its own. On the ``user`` lane only the conversations a user ended are written
    here; the rest are handed off like any background summary. ``handoff.summary_queue`` picks the queue
    of a handed-off summary: user-ended, the rewrite of an automatic conversation's, or a first summary.
    """
    pass_budget.checkpoint()
    rows = await run_blocking(db_executor, pending_processing, uid)
    # User-ended rows run first; once only background rows remain, a budget yield hands back to conversations-v3.
    rows = sorted(rows, key=lambda row: not (row is not None and policy.manual_intent(row)))
    memory_owed = False
    for row in rows:
        if row is None or not python_owns_finalization(row):
            continue
        if sweep_delivery.get() and not await run_blocking(
            db_executor, writers.prepare_sweep_summary, uid, row['id'], row, datetime.now(timezone.utc)
        ):
            continue
        user_ended = policy.manual_intent(row)
        pass_budget.set_background_continuation(not user_ended)
        pass_budget.checkpoint()
        row_lane = lane if lane == handoff.USER and user_ended else handoff.BACKGROUND
        outcome = await handoff.hand_off(
            uid,
            row_lane,
            handoff.SUMMARY,
            enqueue=partial(
                triggers.enqueue_summary,
                uid,
                row,
                source='summary_handoff',
                **({'user_ended': True} if user_ended else {}),
            ),
            run=partial(summarise, uid, row['id'], **({'lane': row_lane} if row_lane != handoff.BACKGROUND else {})),
        )
        if outcome == 'blocked':
            return
        if outcome == 'busy':
            await run_blocking(
                db_executor,
                enqueue,
                uid,
                source='processing_retry',
                at=datetime.now(timezone.utc) + timedelta(minutes=1),
            )
        memory_owed = memory_owed or outcome == 'memory_owed'
    pass_budget.set_background_continuation(True)
    await _after_summaries(uid, lane, memory_owed=memory_owed)


async def _after_summaries(uid, lane=handoff.BACKGROUND, *, memory_owed=False):
    """What settled summaries leave owed for the owner: the created delivery and memory extraction."""
    # Settled notes arm the conversation-created obligation; deliver after every summary lease is released.
    # Imported here: the webhook fanout's LLM/app graph must not join process_conversation's import graph,
    # which loads this module at import time (listen, pusher and sync all import it).
    from utils.conversations.v3 import created, memory

    await created.deliver(uid)
    if memory_owed:
        # A summary pass of this task left memory extraction out and armed it on the row
        # (v3_memory_pending). Only then is the owner's marker query paid: a pass that wrote no summary
        # here, or wrote one with its memories as before the split, reads nothing more than it did.
        await memory.deliver(uid, **({'lane': lane} if lane != handoff.BACKGROUND else {}))


async def run_summary_task(uid, cid):
    """A task on the summary queue: one conversation's summary, then what it leaves owed."""
    # The hand-offs below are decided on this event loop: learn the account's switch first.
    await reliability_experiments.warm(uid)
    outcome = await summarise(uid, cid)
    if outcome not in ('busy', 'deferred', 'blocked'):
        await _after_summaries(uid, memory_owed=outcome == 'memory_owed')
    # busy and deferred leave the summary owed: the route answers them as a retry, so the queue delivers
    # the task again instead of its finished name holding the work back.
    return 'done' if outcome == 'memory_owed' else outcome


def _load_processing_row(uid, cid):
    snapshot = store.user_conversations(store.get_firestore_client(), uid).document(cid).get()
    return store.decode_row(uid, snapshot) if snapshot.exists else None


PROCESSING_SCAN_MAX_PAGES = 4


def pending_processing(uid):
    client = store.get_firestore_client()
    now = datetime.now(timezone.utc)
    query = (
        store.user_conversations(client, uid)
        .where(filter=FieldFilter('v3_process_pending', '==', True))
        .order_by('__name__')
        .limit(store.LIMIT)
    )
    due = []
    page = query
    # At most four pages (512 document reads), and at most 128 decoded results.
    for _ in range(PROCESSING_SCAN_MAX_PAGES):
        snapshots = list(page.stream())
        for doc in snapshots:
            data = doc.to_dict() or {}
            if policy.processing_due(data, now) and conversations_db.end_record_repair(uid, data) is not None:
                try:
                    due.append(store.decode_row(uid, doc, data=data))
                except MultipartTranscriptUnreadable:
                    # It stays owed. One damaged card must not hold back the others.
                    record_fallback(
                        component='conversations_v3',
                        from_mode='pending_summary',
                        to_mode='row_skipped',
                        reason='malformed',
                        outcome='degraded',
                        log=logger,
                    )
                    continue
                if len(due) == store.LIMIT:
                    return due
        if len(snapshots) < store.LIMIT:
            break
        page = query.start_after(snapshots[-1])
    return due


# _process outcomes: the pass could not begin now and the row still owes its summary. With DELETION_WAIT a delete is
# still releasing its claims, or the deletion state could not be read.
NOT_BEGUN = 'not_begun'
DELETION_WAIT = 'deletion_wait'


def _process(uid, row, token, lane=handoff.BACKGROUND):
    from utils.conversations.v3.processing import settle_deleted_text

    if not row or not python_owns_finalization(row):
        return
    if row.get('deleted') or row.get('is_locked') or pre_pairing_quarantine.is_pre_pairing_quarantined(row):
        writers.settle_processing(uid, row['id'], token, row.get('sync_content_revision'), None, skipped=True)
        return
    try:
        card = media_disclosure.read_card(uid, row['id'], row, owner=True, for_notes=True)
    except media_disclosure.CardUnreadable:
        return DELETION_WAIT
    if card.holds_deleted:
        if card.releasing:
            return DELETION_WAIT
        settle_deleted_text(uid, row, token)
        return
    if policy.transcription_failed(row):
        writers.fail_processing(
            uid,
            row['id'],
            token,
            row.get('sync_content_revision'),
            content_hash=writers.processing_hash(row),
            retryable=bool(row.get('transcript_segments')),
        )
        return
    backfill_prior = {} if row.get('backfilled') else None
    began = writers.begin_processing(uid, row, token, backfill_prior=backfill_prior)
    if began is not True:
        # TERMINAL settled the row as failed. False is "not now" (not due yet, or its source is being
        # repaired): the row still owes its summary, which a task of the summary stage must not swallow.
        return None if began is writers.TERMINAL else NOT_BEGUN
    manual = policy.manual_intent(row)
    publisher = (
        finish_stream.Publisher(uid, row, token)
        if manual and finish_stream.enabled() and not row.get('backfilled')
        else None
    )
    try:
        return _process_started(uid, row, token, lane, backfill_prior, manual, publisher)
    except Exception:
        if publisher:
            publisher.send('failed')
        raise


def _process_started(uid, row, token, lane, backfill_prior, manual, publisher):
    from utils.conversations import lifecycle
    from utils.conversations.process_conversation import process_conversation
    from utils.conversations.v3 import memory as v3_memory

    texts = [s.get('text') or '' for s in row.get('transcript_segments') or []]
    words = sum(map(text_word_count, texts))
    below_minimum = words < MIN_TASK_WORDS
    passive = row.get('kind') in {'media', 'background'}
    notes = transcript_only = False
    result, stored_at = None, []
    tail_words = None
    # Memory extraction is its own stage for an account whose stages are split (handoff.py): this pass
    # then leaves it out and the settle below records that the conversation owes it.
    defer_memory = handoff.step(uid, lane, handoff.MEMORY) == handoff.ENQUEUE
    memory_owed = []
    if passive or (not manual and below_minimum):
        lifecycle.complete(uid, row['id'])
    else:
        notes = True
        persisted = []

        def summary_persisted(current):
            # process_conversation reports its canonical write here, before folder assignment, memory
            # extraction and the other derived effects. Experiment fast_end_feedback shows the row as done
            # at that moment instead of after them; settle_processing below still owns the obligation.
            # Off, this is the baseline observer and nothing else is written.
            persisted.append(current)
            if current and not stored_at:
                stored_at.append(datetime.now(timezone.utc))
            show_early = bool(current and publisher)
            if current and reliability_experiments.enabled('fast_end_feedback', uid):
                show_early = True
            if show_early:
                try:
                    if writers.show_summary_stored(uid, row['id'], token):
                        logger.info('event=v3_summary_shown_early outcome=shown')
                        if publisher:
                            publisher.send('stored')
                        summary_wake.publish(uid, row['id'])
                except Exception as error:
                    logger.warning('event=v3_summary_shown_early outcome=error exception_type=%s', type(error).__name__)

        # Experiment live_words_cascade: the live words the phone showed before the End that closed this
        # conversation, less what stored text covers, follow the transcript in the notes prompt. Off, or
        # for a conversation no End closed, the text is empty and the prompt is the baseline.
        # A listed source authorizes only the words already on the card.
        tail_text, tail_words, tail_since = (
            ('', None, None) if card.listed_source else live_tail.for_conversation(uid, row)
        )
        if tail_words is not None:
            # The count is stamped before the notes are written, not when the pass settles: the batch
            # text for the same speech usually lands within seconds, while this pass is still running,
            # and the grouping pass must already find the count to know that speech is not new to the
            # notes. A pass that fails is run again and stamps again from what is uncovered then.
            try:
                writers.note_summary_tail(uid, row['id'], token, tail_words, tail_since)
            except Exception as error:
                logger.warning('event=v3_live_tail outcome=stamp_error exception_type=%s', type(error).__name__)
        summary_lease = None
        if not (manual or row.get('backfilled') or row.get('v3_unlocked') or policy.live_summary_target(row)):
            summary_lease = (row['id'], token, row.get('finished_at'))
        try:
            with (
                fence.writer(uid, row['id'], token, native_binding=row.get(policy.NATIVE_MANUAL_BINDING)),
                models.notes_mode(
                    uid,
                    backfilled=bool(row.get('backfilled')),
                    background_lease=summary_lease,
                    emit=publisher,
                ),
                live_tail.summarising(tail_text),
                speaker_budget.path('end' if manual else 'backfill' if row.get('backfilled') else 'summary'),
            ):
                result = process_conversation(
                    uid,
                    row.get('language') or 'en',
                    Conversation(**row),
                    persistence_observer=summary_persisted,
                    before_persist=media_disclosure.refuse_deleted_text(uid, row['id'], row, admitted=card),
                    # Backfilled rows take the live trigger so relevance, speaker and meeting context and the
                    # short-clip floor match live notes; process_conversation withholds their derived effects.
                    trigger=ProcessingTrigger.CAPTURE_END,
                    **(
                        {
                            'defer_memory_extraction': True,
                            'memory_deferred_observer': lambda: memory_owed.append(True),
                        }
                        if defer_memory
                        else {}
                    ),
                    # Inline background memory extraction (an account whose stages are not split) gets the
                    # same memory_l1 Flex scope as the memory stage. The summary's own Flex scope is nested
                    # inside the model call and has ended by then.
                    **(
                        {'memory_flex': partial(v3_memory.flex_scope, row.get('finished_at'))}
                        if not (defer_memory or manual or row.get('backfilled'))
                        else {}
                    ),
                )
                decline = fence.persistence_declined()
        except (
            pass_budget.PassBudgetSpent,
            ConversationMarkersUnavailable,
            models.BackfillNotesDeletionBlocked,
            models.BackfillNotesAdmissionTimeout,
        ) as error:
            if backfill_prior is not None:
                writers.park_backfill_processing(uid, row['id'], token, backfill_prior)
            elif isinstance(error, (pass_budget.PassBudgetSpent, ConversationMarkersUnavailable)):
                writers.refund_processing_attempt(uid, row, token)
            raise
        if decline is not None:
            writers.settle_processing(
                uid, row['id'], token, row.get('sync_content_revision'), None, skipped=True, decline=decline
            )
            if publisher:
                publisher.send('failed')
            return
        if getattr(result.status, 'value', result.status) == 'failed':
            writers.fail_processing(
                uid, row['id'], token, row.get('sync_content_revision'), content_hash=writers.processing_hash(row)
            )
            if publisher:
                publisher.send('failed')
            return
        if not persisted or not persisted[-1] or getattr(result.status, 'value', result.status) != 'completed':
            raise RuntimeError('v3_processing_not_completed')
        # The custom-STT budget stop stores the transcript only: no notes, and coverage stays open for on-open notes.
        notes = not (transcript_only := bool(row.get('uses_custom_stt')) and not present(result.structured))
        if not transcript_only:
            summary_write = 'rewrite' if row.get('v3_rewrites') else 'first'
            metrics.safe_metric(lambda: metrics.SUMMARY_WRITES.labels(summary_write).inc())
            record_custody_cohort_signal(uid, f'summary_{summary_write}')
    metrics.safe_metric(lambda: metrics.observe_summary_latency(row, manual, datetime.now(timezone.utc), uid))
    # Every account, no experiment: the End request that ended this conversation, for the End request
    # series, stamped on the row by the settle below (end_requests.py). Empty for any other row.
    end_request = end_requests.at_summary(uid, row, stored_at[0] if stored_at else None, result)
    memory_args: dict[str, Any] = {'memory_hash': writers.processing_hash(row)} if memory_owed else {}
    word_floor_outcomes = None
    if not (passive or manual or row.get('backfilled') or row.get('v3_rewrites')) and any(
        map(has_unspaced_script, texts)
    ):
        legacy_below = sum(len(text.split()) for text in texts) < MIN_TASK_WORDS
        word_floor_outcomes = (legacy_below, below_minimum)
    writers.settle_processing(
        uid,
        row['id'],
        token,
        row.get('sync_content_revision'),
        None if transcript_only else row['finished_at'],
        notes=notes,
        content_hash=writers.processing_hash(row),
        word_floor_outcomes=word_floor_outcomes,
        # Experiment live_words_cascade: how many tail words this summary used, for the rewrite rule.
        tail_words=tail_words if notes and tail_words is not None else None,
        **memory_args,
        **end_request,
    )
    if notes and (row.get('v3_quiet_repair') or policy.flag(result, 'v3_quiet_repair')):
        try:
            enqueue_memory(uid)
        except Exception as error:
            logger.warning('event=v3_quiet_memory outcome=wake_error exception_type=%s', type(error).__name__)
    # Experiment fast_end_feedback: a client waiting on this row (GET .../summary/wait) is woken again at
    # the end of the pass, for the passes that had no early summary write. Off, nothing is published.
    summary_wake.publish(uid, row['id'])
    if publisher:
        publisher.send('settled')
    # True tells the caller that this pass armed the memory marker (None, as before, in every other case).
    return True if memory_owed else None


def _sweep_summary_task(uid, cid, row):
    """The sweep's hand-off for one owed summary: True when the summary stage has (or just got) its task.

    For an owner whose stages are split, waking the builder for an owed summary would only spend a pass
    on handing it off again; during a summary backlog that is one idle builder pass per waiting
    conversation per sweep. False (always, for every other owner, and when the task cannot be created)
    leaves the sweep to wake the builder as before.
    """
    if handoff.step(uid, handoff.BACKGROUND, handoff.SUMMARY) != handoff.ENQUEUE:
        return False
    try:
        triggers.enqueue_summary(
            uid,
            {**row, 'id': cid},
            source='sweep',
            **({'user_ended': True} if policy.manual_intent(row) else {}),
        )
    except Exception as error:
        handoff.fell_back(handoff.SUMMARY, error)
        return False
    return True


SweepIncomplete = recovery_sweep.SweepIncomplete


async def _sweep_stale_owners(client, now, users, attempted=None):
    """Give recent markers first use of the wake budget, independently of the older pass."""
    stop_at = time.monotonic() + recovery_sweep.STALE_WORK_SECONDS
    recent = now - recovery_sweep.RECENT_AGE
    oldest = now - recovery_sweep.MAX_PENDING_AGE
    failures = consecutive = 0
    attempted = set() if attempted is None else attempted
    held = {} if size_quarantine_filters() else None
    cutoff = now - timedelta(minutes=10)
    probe = (
        client.collection_group('conversations')
        .where(filter=FieldFilter('v3_pending', '==', True))
        .where(filter=FieldFilter('v3_pending_since', '<=', cutoff))
        .order_by('v3_pending_since')
        .order_by('__name__')
        .select(['v3_pending_since'])
        .limit(recovery_sweep.PROBE_ROWS)
    )
    sample = await run_blocking(db_executor, lambda: list(probe.stream()))
    complete = len(sample) < recovery_sweep.PROBE_ROWS
    remaining = recovery_sweep.STALE_ROWS - len(sample)

    async def scan(key, lower, upper, limit, reserve=0):
        nonlocal failures, consecutive, remaining
        position = await run_blocking(db_executor, recovery_sweep.stale_position, client, key)
        cursor = None
        priority = key == recovery_sweep.RECENT_CURSOR_KEY
        if position:
            horizon, cursor = position
            # Only the older pass freezes its horizon. Each priority scan includes new arrivals.
            # Clamp hints from the previous, unbounded sweep to the current window.
            if not priority:
                upper = min(upper, horizon)

        def budget_left():
            return len(attempted) < limit and time.monotonic() < stop_at

        page_size = min(1000, limit - len(attempted))
        last = None
        while last is None or budget_left():
            size = min(page_size, remaining - reserve)
            if complete:
                rows = []
                for doc in sample:
                    at = doc.to_dict()['v3_pending_since']
                    if at < lower or (at > upper if priority else at >= upper):
                        continue
                    if cursor and (at, doc.reference.path) <= (cursor[0], cursor[1].path):
                        continue
                    rows.append(doc)
            else:
                if size <= 0:
                    break
                query = (
                    client.collection_group('conversations')
                    .where(filter=FieldFilter('v3_pending', '==', True))
                    .where(filter=FieldFilter('v3_pending_since', '>=', lower))
                    .where(filter=FieldFilter('v3_pending_since', '<=' if priority else '<', upper))
                    .order_by('v3_pending_since')
                    .order_by('__name__')
                    .select(['v3_pending_since'])
                    .limit(size)
                )
                if cursor is not None:
                    query = query.start_after(cursor)
                rows = await run_blocking(db_executor, lambda: list(query.stream()))
                remaining -= len(rows)
            for doc in rows:
                if last is not None and not budget_left():
                    break
                last = doc
                parts = doc.reference.path.split('/')
                if len(parts) != 4 or parts[0] != 'users':
                    continue
                uid, rid = parts[1], parts[3]
                try:
                    since = doc.to_dict()['v3_pending_since']
                    metrics.PENDING_AGE.observe((now - since).total_seconds())
                except Exception as error:
                    failures += recovery_sweep.failure('stale_owners', error)
                    continue
                # A held row on one page must not suppress a runnable row on the next (SCA-2918).
                if held is not None:
                    if uid not in held:
                        held[uid] = await run_blocking(db_executor, recovery_sweep.held_recordings, uid)
                    if rid in held[uid]:
                        metrics.safe_metric(lambda: metrics.QUARANTINED_PENDING.inc())
                        continue
                if uid in attempted:
                    continue
                attempted.add(uid)
                try:
                    await run_blocking(db_executor, enqueue, uid, source='sweep')
                except Exception as error:
                    failures += recovery_sweep.failure('stale_owners', error)
                    consecutive += 1
                    if consecutive >= recovery_sweep.WAKE_FAILURE_LIMIT:
                        recovery_sweep.stopped('stale_owners')
                        return False
                    continue
                consecutive = 0
                users.add(uid)
            else:
                if complete or len(rows) < size:
                    if position:
                        await run_blocking(db_executor, recovery_sweep.save_stale_position, key, upper, None)
                    return time.monotonic() < stop_at
                cursor = rows[-1]

        await run_blocking(db_executor, recovery_sweep.save_stale_position, key, upper, last)
        metrics.safe_metric(lambda: metrics.SWEEP_STEPS.labels('stale_owners', 'deferred').inc())
        return time.monotonic() < stop_at

    if await scan(
        recovery_sweep.RECENT_CURSOR_KEY,
        recent,
        cutoff,
        recovery_sweep.RECENT_OWNER_LIMIT,
        recovery_sweep.OLDER_RESERVE,
    ):
        await scan(recovery_sweep.STALE_CURSOR_KEY, oldest, recent, recovery_sweep.STALE_OWNER_LIMIT)

    if complete:
        count = sum(doc.to_dict()['v3_pending_since'] < oldest for doc in sample)
    else:
        expired = (
            client.collection_group('conversations')
            .where(filter=FieldFilter('v3_pending', '==', True))
            .where(filter=FieldFilter('v3_pending_since', '<', oldest))
        )
        try:
            count = await run_blocking(db_executor, lambda: expired.count().get(timeout=5, retry=None)[0][0].value)
        except Exception as error:
            logger.warning(
                'event=v3_sweep phase=stale_owners count_unavailable exception_type=%s', type(error).__name__
            )
            return failures
    metrics.safe_metric(lambda: metrics.SWEEP_OUTSIDE_WINDOW.set(count))
    logger.info('event=v3_sweep phase=stale_owners outside_window=%d', count)
    return failures


async def _sweep_processing(client, now, users, attempted=None):
    """Rotate by name on the existing single-field index. Newest text first within each page."""
    failures = consecutive = expired = 0
    attempted = set(users) if attempted is None else attempted
    refused = set()
    key = recovery_sweep.PROCESSING_CURSOR_KEY
    position = await run_blocking(db_executor, recovery_sweep.stale_position, client, key)
    cursor = position
    remaining = recovery_sweep.PROCESSING_ROWS
    stop_at = time.monotonic() + recovery_sweep.PROCESSING_WORK_SECONDS
    while remaining and len(attempted) < recovery_sweep.OWNER_LIMIT:
        # Even if every row belongs to a different owner we can finish the entire
        # page before advancing the name cursor. No timestamp index is required.
        size = min(32, remaining, recovery_sweep.OWNER_LIMIT - len(attempted))
        query = (
            client.collection_group('conversations')
            .where(filter=FieldFilter('v3_process_pending', '==', True))
            .order_by('__name__')
            .select(
                [
                    'finalization_engine',
                    'finalization_owner_epoch',
                    'v3_process_retry_after',
                    'v3_derived',
                    'manual_end',
                    'kind',
                    policy.END_RECORD,
                    'v3_rewrites',
                    'end_tail_rewrite',
                    'v3_process_attempts',
                    'sync_content_revision',
                    'v3_quiet_repair',
                    'v3_notes_written',
                    SPEECH_LANDED_FIELD,
                    'finished_at',
                    'created_at',
                ]
            )
            .limit(size)
        )
        if cursor is not None:
            query = query.start_after(cursor)
        processing = await run_blocking(db_executor, lambda: list(query.stream()))
        remaining -= len(processing)
        due = []
        for doc in processing:
            row = doc.to_dict() or {}
            if not python_owns_finalization(row) or not policy.processing_due(row, now):
                continue
            age = quiet_late.sweep_age(row, now)
            if age is None:
                failures += recovery_sweep.failure('processing', ValueError('missing text clock'))
                continue
            if age > recovery_sweep.MAX_PENDING_AGE:
                expired += 1
                continue
            due.append((age, doc, row))
        for _, doc, row in sorted(due, key=lambda item: item[0]):
            parts = doc.reference.path.split('/')
            if len(parts) != 4 or parts[0] != 'users':
                continue
            uid = parts[1]
            if uid in refused:
                continue
            attempted.add(uid)
            try:
                if row.get(policy.END_RECORD):
                    # Only this repair needs stored speech. Keep blobs out of discovery.
                    snapshot = await run_blocking(
                        db_executor,
                        doc.reference.get,
                        field_paths=[policy.END_RECORD, 'transcript_segments', 'transcript_segments_compressed'],
                    )
                    if (
                        not snapshot.exists
                        or await run_blocking(db_executor, conversations_db.end_record_repair, uid, snapshot.to_dict())
                        is None
                    ):
                        continue
                if not await run_blocking(
                    db_executor, writers.prepare_sweep_summary, uid, parts[3], row, now, firestore_client=client
                ):
                    continue
                handed_off = await run_blocking(db_executor, _sweep_summary_task, uid, parts[3], row)
            except Exception as error:
                # One unreadable row must not hide the rows after it.
                failures += recovery_sweep.failure('processing', error)
                continue
            # With split stages the owed summary has its own task (this re-creates a lost one; a waiting
            # one refuses the duplicate), so no builder pass is spent on it.
            if not handed_off:
                if uid in users:
                    continue
                try:
                    await run_blocking(db_executor, enqueue, uid, source='sweep')
                except Exception as error:
                    failures += recovery_sweep.failure('processing', error)
                    refused.add(uid)
                    consecutive += 1
                    if consecutive >= recovery_sweep.WAKE_FAILURE_LIMIT:
                        recovery_sweep.stopped('processing')
                        logger.info('event=v3_sweep phase=processing outside_window=%d', expired)
                        return failures
                    continue
            consecutive = 0
            users.add(uid)
        if len(processing) < size:
            if position:
                await run_blocking(db_executor, recovery_sweep.save_stale_position, key, now, None)
            break
        cursor = processing[-1]
        if time.monotonic() >= stop_at or not remaining or len(attempted) >= recovery_sweep.OWNER_LIMIT:
            await run_blocking(db_executor, recovery_sweep.save_stale_position, key, now, cursor)
            break
    logger.info('event=v3_sweep phase=processing outside_window=%d', expired)
    return failures


async def _sweep_audio_purges(client, now):
    """Run due audio purges. A failed one keeps its own durable retry, so it is not a sweep failure."""
    if released_audio_purge_paused():
        return await controlled_purge.sweep(client) if controlled_recording_purge() else 0
    cursor = None
    while True:
        query = (
            client.collection_group('conversations')
            .where(filter=FieldFilter('v3_audio_purge_pending', '==', True))
            .order_by('__name__')
            .limit(1000)
        )
        if cursor is not None:
            query = query.start_after(cursor)
        purges = await run_blocking(db_executor, lambda: list(query.stream()))
        for doc in purges:
            parts = doc.reference.path.split('/')
            retry_at = (doc.to_dict() or {}).get('v3_audio_purge_retry_after')
            if len(parts) == 4 and parts[0] == 'users' and (not retry_at or retry_at <= now):
                try:
                    await run_blocking(storage_executor, purge_audio, parts[1], parts[3])
                except Exception as exc:
                    logger.warning('event=v3_audio_purge outcome=retry exception_type=%s', type(exc).__name__)
                    try:
                        await run_blocking(
                            db_executor,
                            conversations_db.update_conversation,
                            parts[1],
                            parts[3],
                            {
                                'v3_audio_purge_pending': True,
                                'v3_audio_purge_retry_after': now + timedelta(minutes=5),
                                'v3_audio_purge_attempts': int(
                                    (doc.to_dict() or {}).get('v3_audio_purge_attempts') or 0
                                )
                                + 1,
                            },
                        )
                    except Exception as state_error:
                        # The original pending obligation still survives a failed retry-state write.
                        logger.warning(
                            'event=v3_audio_purge_retry_state outcome=pending exception_type=%s',
                            type(state_error).__name__,
                        )
        if len(purges) < 1000:
            break
        cursor = purges[-1]
    return 0


async def sweep():
    """Recover owed work, one phase after another. A failure never keeps a later owner or phase from running.

    Returns the number of owners that had work started; raises ``SweepIncomplete`` at the end if anything failed.
    """
    from utils.conversations.v3 import memory

    client = await recovery_sweep.open_client(store.get_firestore_client)
    now = datetime.now(timezone.utc)
    users = set()
    attempted = set()
    failures = 0
    for phase, run in (
        ('stale_owners', partial(_sweep_stale_owners, client, now, users, attempted)),
        ('processing', partial(_sweep_processing, client, now, users, attempted)),
        ('audio_purges', partial(_sweep_audio_purges, client, now)),
        ('transcript_parts', partial(recovery_sweep.retire_parts, now)),
        ('memory', partial(memory.redrive_pending, client, now)),
    ):
        if phase == 'audio_purges' and released_audio_purge_paused() and not controlled_recording_purge():
            recovery_sweep.paused(phase)
            continue
        failures += await recovery_sweep.run_phase(phase, run)
    if failures:
        raise SweepIncomplete(f'v3 sweep finished with {failures} failures')
    return len(users)


BACKFILL_NOTES_CONCURRENCY = 4
BACKFILL_NOTES_ATTEMPTS = 3
BACKFILL_SCAN_MAX_PAGES = 8


async def drain_backfill(uid, *, deadline, after=None, keep_going=None, concurrency=BACKFILL_NOTES_CONCURRENCY):
    """Notes for backfilled rows, through the same _process as live, a few at a time until deadline.

    Returns counts; ``remaining`` > 0 asks the caller for a continuation task. ``keep_going`` is
    checked before each chunk so an undo stops new notes work, and so is the account-deletion marker:
    once deletion starts no transcript goes to the notes model (``account_deletion`` is set).
    A row that waits for a deletion stays owed, uses no attempt and counts as ``deletion_wait``.
    """
    counts: dict[str, Any] = {'processed': 0, 'failed': 0, 'retry': 0, 'busy': 0, 'remaining': 0, 'account_deletion': 0}
    pages_left = BACKFILL_SCAN_MAX_PAGES

    async def scan(cursor):
        nonlocal pages_left
        foreign = 0
        while pages_left and time.monotonic() < deadline:
            pages_left -= 1
            page = await run_blocking(
                db_executor, store.pending_backfill_processing, uid, after=cursor, deadline=deadline
            )
            if page is None:
                break
            pending, next_cursor = page
            rows = [row for row in pending if python_owns_finalization(row)]
            foreign += len(pending) - len(rows)
            if rows or not pending or next_cursor is None:
                return rows, cursor, foreign, False
            cursor = next_cursor
        return [], cursor, foreign, True

    rows, cursor, foreign, paused = await scan(after)

    async def one(row):
        try:
            token = await run_blocking(db_executor, leases.acquire, uid, 'summary-' + row['id'])
        except Conflict as error:
            if str(error) != 'account_deletion':
                raise
            counts['account_deletion'] = 1
            return
        if token is None:
            counts['busy'] += 1
            return
        try:
            if await run_blocking(db_executor, store.account_deletion_blocks_user_work, uid, fresh=True):
                counts['account_deletion'] = 1
                return
            failed = False
            try:
                result = await _process_leased(uid, row, token)
                if result == DELETION_WAIT or (result == NOT_BEGUN and not policy.awaiting_end_transcript(row)):
                    counts[result] = counts.get(result, 0) + 1
                    return
            except models.BackfillNotesDeletionBlocked:
                counts['account_deletion'] = 1
                return
            except Exception as error:
                failed = True
                logger.warning('event=v3_backfill_notes outcome=error exception_type=%s', type(error).__name__)
            outcome = await run_blocking(
                db_executor,
                writers.settle_backfill_processing,
                uid,
                row['id'],
                token=token,
                revision=row.get('sync_content_revision'),
                failed=failed,
                max_attempts=BACKFILL_NOTES_ATTEMPTS,
            )
        finally:
            await run_blocking(db_executor, leases.release, uid, 'summary-' + row['id'], token)
        counts['processed' if outcome in ('settled', 'absent') else outcome] += 1

    for start in range(0, len(rows), concurrency):
        if (
            counts['account_deletion']
            or time.monotonic() >= deadline
            or (keep_going is not None and not await keep_going())
        ):
            break
        if await run_blocking(db_executor, store.account_deletion_blocks_user_work, uid, fresh=True):
            counts['account_deletion'] = 1
            break  # still count what remains owed below
        await asyncio.gather(*(one(row) for row in rows[start : start + concurrency]))
    if rows:
        pending, tail_cursor, tail_foreign, paused = await scan(cursor)
        # Earlier skipped rows still owe notes. A rescan of the actionable
        # page may see the same foreign rows, so combine counts conservatively.
        foreign = max(foreign, tail_foreign) if cursor != after else tail_foreign
        rows, cursor = pending, tail_cursor
    # A suffix scan cannot certify that the skipped prefix is empty. At the
    # end of the suffix, wrap to the head on the delayed continuation.
    foreign = max(foreign, int(cursor is not None))
    counts['remaining'] = max(len(rows) + foreign, int(paused))
    counts['ownership_blocked'] = foreign
    counts['scan_pending'] = paused
    next_cursor = cursor if paused or rows else None
    if next_cursor != after:
        counts['scan_after'] = next_cursor
    return counts


class AudioPurgeGoWaiting(RuntimeError):
    """Go Batch still holds speech for this recording that no card shows yet, or could not be asked."""


class AudioPurgeIntakesPending(RuntimeError):
    """The recording's batch-intake purge obligation has not run yet; the blobs wait for it."""


def _assert_erasure_permitted(uid):
    """The obligation runner's hold preflight; a held purge stays owed and the sweep re-checks it."""
    try:
        legal_holds.assert_account_deletion_permitted(uid)
    except legal_holds.LegalHoldActive:
        metrics.AUDIO_PURGES.labels('held').inc()
        raise


def purge_audio(uid, rid):
    """Erase a released recording. Custody intakes go before the blobs; any failure raises for the retry.

    Nothing is deleted under an active legal hold: the hold is checked before the
    claim, the inline intake purge runs under the account gate a synchronous user
    delete holds (its acquisition re-checks the hold), and every blob deletion runs
    under one audio-deletion gate, which a hold cannot overtake. Each step is
    idempotent and the pending bit clears last.
    """
    _assert_erasure_permitted(uid)
    from database.conversation_tombstones import MergeDepthExceeded

    try:
        go_sources = store.go_purge_sources(uid, rid)
        if not all([batch_go_privacy.close_conversation(uid, source) for source in sorted(go_sources)]):
            metrics.AUDIO_PURGES.labels('go_waiting').inc()
            raise AudioPurgeGoWaiting('Go Batch has unfinished speech for the recording')
        claim = store.claim_audio_purge(
            uid,
            rid,
            defer_intake_purge=cloud_tasks.is_conversation_batch_purge_dispatch_configured(),
            go_closed=go_sources,
        )
    except MergeDepthExceeded:
        # Both the preflight and the transaction follow redirects. Leave the pending bit set.
        metrics.AUDIO_PURGES.labels('hop_limit').inc()
        return
    if not claim:
        return
    if claim.custody_invalidated:
        metrics.AUDIO_PURGES.labels('custody_invalidated').inc()
    if claim.intakes == 'pending':
        metrics.AUDIO_PURGES.labels('intakes_pending').inc()
        raise AudioPurgeIntakesPending('record WAL intake purge obligation still armed')
    if claim.intakes == 'inline':
        # The same per-conversation purge a user delete runs (record_deletion) under the same gate,
        # for the recording and each retained donor; the claim wrote their tombstones.
        try:
            with legal_holds.destructive_operation_gate(uid, kind=batch_purge_jobs.GATE_KIND):
                for owner in (rid, *claim.donor_ids):
                    batch_pipeline_purge.purge_batch_owner(uid, conversation_id=owner)
        except legal_holds.LegalHoldActive:
            metrics.AUDIO_PURGES.labels('held').inc()
            raise
        except Exception:
            metrics.AUDIO_PURGES.labels('intakes_failed').inc()
            raise
    # One account gate spans every irreversible blob deletion: the chunks saved for Go Batch under each merged
    # source, each donor's prefixes, canonical packs and the recording's raw prefixes. Its acquisition
    # re-checks the hold transactionally, and while it runs place_legal_hold refuses, so no hold can land
    # between the canonical and the prefix deletes.
    # The recording comes last: a merge copy that is still running needs its source, so once the sources are
    # gone nothing new can reach the recording. The claim owes later erasures for a copy already under way.
    # The storage helpers' own audio gate nests in this one (same uid and kind) rather than releasing it.
    try:
        with storage.audio_purge_gate(uid):
            claim = store.claim_audio_purge(uid, rid, go_closed=go_sources, verify=claim)
            if not claim:
                return
            for source in claim.go_source_ids:
                storage.delete_conversation_chunks(uid, source)
            # A merge target's retained donors served only this recording, as a user delete erases them:
            # each donor's own prefixes, then their canonical packs with the recording's.
            for donor in claim.donor_ids:
                storage.delete_conversation_audio_files(uid, donor, source_of=rid)
            packs: dict[str, Any] = {'source_ids': list(claim.donor_ids)} if claim.donor_ids else {}
            storage.delete_privacy_conversation_audio(uid, rid, recording_purge=True, **packs)
    except legal_holds.LegalHoldActive:
        metrics.AUDIO_PURGES.labels('held').inc()
        raise
    if claim.blocked:
        conversations_db.update_conversation(
            uid, rid, {'v3_audio_purge_retry_after': datetime.now(timezone.utc) + timedelta(days=1)}
        )
        metrics.AUDIO_PURGES.labels('blocked').inc()
        return
    done = {'v3_audio_purge_pending': False, 'audio_files': []}
    if claim.donor_ids:
        # The donor list is the last identifier the erase needed; it goes with the pending bit.
        done[store.AUDIO_PURGE_DONORS_FIELD] = []
    if claim.go_source_ids:
        done[store.AUDIO_PURGE_GO_SOURCES_FIELD] = []
    conversations_db.update_conversation(uid, rid, done)
    metrics.AUDIO_PURGES.labels('erased').inc()


async def measure_legacy_users():
    client = await run_blocking(db_executor, store.get_firestore_client)
    since = datetime.now(timezone.utc) - timedelta(days=1)
    page_size = 10000
    snapshots = await run_blocking(
        db_executor,
        lambda: list(
            client.collection_group('conversations')
            .where(filter=FieldFilter('source', 'in', ['omi', 'phone']))
            .where(filter=FieldFilter('created_at', '>=', since))
            .select(['source', 'created_at', 'recording', 'v3_derived'])
            .limit(page_size + 1)
            .stream()
        ),
    )
    truncated = len(snapshots) > page_size
    if truncated:
        logger.warning('legacy_user_measurement_truncated')
    latest = {}
    for snapshot in snapshots[:page_size]:
        row = snapshot.to_dict() or {}
        parts = snapshot.reference.path.split('/')
        if len(parts) != 4 or parts[0] != 'users' or row.get('v3_derived'):
            continue
        uid = parts[1]
        if uid not in latest or row['created_at'] > latest[uid]['created_at']:
            latest[uid] = row
    count = sum(not r.get('recording') for r in latest.values())
    metrics.NON_V3.set(count)
    result = {'active_legacy_users': count, 'measured_at': datetime.now(timezone.utc).isoformat()}
    if truncated:
        result.update(truncated=True, lower_bound=True)
    return result


def has_pending(uid: str, deferred: Collection[str] = (), now: datetime | None = None) -> bool:
    if settle_older_enabled(uid):
        return _has_owed_work(uid, deferred, now or datetime.now(timezone.utc))
    # One beyond the deferred sources is enough to find any newly owed work.
    pending = (
        store.user_conversations(store.get_firestore_client(), uid)
        .where(filter=FieldFilter('v3_pending', '==', True))
        .select(['v3_pending'])  # Only ids are needed: up to 65 for an owner holding a full quarantine.
        .limit(len(deferred) + 1)
        .stream()
    )
    return any(doc.id not in deferred for doc in pending)


PENDING_ORDER_SECONDS = 3.0


def _has_owed_work(uid: str, deferred: Collection[str], now: datetime) -> bool:
    """``has_pending`` for an owner whose older stretches settle on landing (#26771).

    A source held until a settlement deadline still ahead is not owed yet (its settlement wake plans it), so held
    sources on other pages cannot keep the pass chain going. Owed work is answered the moment it is read: a later
    failure of the same read cannot lose it."""
    coll = store.user_conversations(store.get_firestore_client(), uid)
    held_seen = False
    for doc in (
        coll.where(filter=FieldFilter('v3_pending', '==', True))
        .select(['v3_pending', 'v3_pending_since', policy.SETTLE_UNTIL_FIELD])  # up to 65 for a full quarantine
        .limit(len(deferred) + 1)
        .stream()
    ):
        if doc.id in deferred:
            continue
        if not _settling(doc.to_dict() or {}, now):
            return True
        held_seen = True
    if not held_seen:
        return False
    # Only sources held until a future settlement deadline showed up: look for owed work ahead of them in pending
    # order. This read only narrows main's answer, so without it (a failure, its short timeout) main's answer stands.
    held = []
    try:
        for doc in (
            coll.where(filter=FieldFilter('v3_pending', '==', True))
            .order_by('v3_pending_since')
            .select(['v3_pending_since', policy.SETTLE_UNTIL_FIELD])
            .limit(len(deferred) + 1)
            .stream(retry=FIRESTORE_NO_RETRY, timeout=PENDING_ORDER_SECONDS)
        ):
            row = doc.to_dict() or {}
            if doc.id in deferred:
                continue
            if not _settling(row, now):
                return True
            if (due := outline.instant(row.get(policy.SETTLE_UNTIL_FIELD))) is not None:
                held.append(due)
    except Exception as error:
        logger.warning('event=v3_pending_order outcome=unread exception_type=%s', type(error).__name__)
        return True
    # The earliest held source off this pass's page keeps its wake, even when the pass that held it could not create
    # it: its settlement task is (re)created here, idempotent by name, and until that succeeds the chain goes on.
    if held:
        try:
            enqueue(uid, source='self_settle', at=min(held), settlement=True)
        except Exception as error:
            logger.warning('event=v3_settle_wake outcome=enqueue_failed exception_type=%s', type(error).__name__)
            record_fallback(
                component='other', from_mode='dispatch', to_mode='none', reason='enqueue_failed', outcome='degraded'
            )
            return True
    return False


def _settling(row, now):
    """Held by an older stretch until a settlement deadline still ahead (``v3_settle_until``, its pending stamp). A
    stamp that is not a valid instant is no hold: the source counts as owed work, as on main."""
    until, since = outline.instant(row.get(policy.SETTLE_UNTIL_FIELD)), outline.instant(row.get('v3_pending_since'))
    return until is not None and until > now and since is not None and since > now
