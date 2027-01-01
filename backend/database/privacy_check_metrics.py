"""Privacy decisions and session census with closed, identifier-free labels."""

import asyncio
from collections import Counter as Counts
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
import inspect
import logging
import hashlib
from dataclasses import dataclass, field
from datetime import timedelta
import threading
import time

from google.api_core import exceptions as google_errors
from prometheus_client import Counter, Gauge, Histogram
from config.plan_catalog import PlanType
from database.batch_privacy_attempt import (
    PrivacyAttempt,
    token_version,
    transaction_snapshot,
    forget_disclosure_token,
    offer_disclosure_token,
)
from database.firestore_tier_context import current_tier
from utils.async_tasks import create_named_task, drain_tasks, wait_for_event
from utils.batch_pipeline.artifact_reads import ArtifactReadLimit

logger = logging.getLogger(__name__)
FAMILIES = frozenset({'batch', 'external', 'tombstone', 'deletion_marker'})
REASONS = frozenset(
    {
        'allow',
        'account_deleted',
        'account_missing',
        'data_protection_changed',
        'privacy_generation_changed',
        'conversation_redirect_cycle',
        'conversation_fence_budget',
        'conversation_deleted',
        'recording_privacy_changed',
        'conversation_redirect_missing',
        'result_lease_lost',
        'destructive_operation',
        'authority_unavailable',
        'unknown',
    }
)
CHECKS = Counter('privacy_checks_total', 'Privacy check decisions', ['family', 'mode', 'reason', 'plan_group'])
CALLS = Counter('privacy_check_calls_total', 'Privacy check calls including invalid inputs', ['family', 'mode'])
STATUS_SKIP = Counter(
    'omi_batch_pipeline_privacy_status_skips_total',
    'Content-free job-status polls that skip the batch privacy check',
    ['path'],
)
DELETE_COMMITS = Counter(
    'omi_conversation_delete_commits_total',
    'Conversation deletes by commit path and outcome; refused lost every retry, recording_full left the cut owed, held changed nothing',
    ['path', 'outcome'],
)
DELETE_CONFLICTS = Counter(
    'omi_conversation_delete_conflicts_total',
    'Repeated conversation delete transactions after contention',
    ['path'],
)
PURGE_COMPLETED = Counter(
    'omi_batch_pipeline_privacy_purge_completed_total',
    'Existing batch privacy sweeps that reached durable completion',
    ['scope'],
)
PURGE_ROWS = Counter(
    'omi_batch_pipeline_privacy_purge_rows_total',
    'Rows handled by completed batch owner privacy sweeps',
    ['scope'],
)
POST_WINDOW_SWEEPS = Counter(
    'omi_batch_pipeline_privacy_post_window_sweeps_total',
    'Delayed privacy sweeps that durably completed',
    ['reason'],
)
POST_WINDOW_DEAD_LETTERS = Counter(
    'omi_batch_pipeline_privacy_post_window_dead_letters_total',
    'Permanent delayed erasure failures retained for recovery',
    ['error'],
)
# Expose a baseline before the first failure so an increase alert sees it.
for error in (
    'artifact_address',
    'artifact_identity',
    'malformed_intent',
    'recording_lane_unproven',
    'scope_history_ambiguous',
    'scope_history_unavailable',
):
    POST_WINDOW_DEAD_LETTERS.labels(error)
POST_WINDOW_OPERATIONS = Counter(
    'omi_batch_pipeline_privacy_post_window_operations_total',
    'Delayed sweep erasure or reconciliation operations, including retry work',
    ['reason', 'sink'],
)
POST_WINDOW_PENDING = Gauge(
    'omi_batch_pipeline_privacy_post_window_pending',
    'Exact count of durable delayed erasure work by phase',
    ['phase'],
)
POST_WINDOW_PENDING_OBSERVED_AT = Gauge(
    'omi_batch_pipeline_privacy_post_window_pending_observed_at_seconds',
    'Unix time of the last successful delayed erasure count by phase',
    ['phase'],
)
POST_WINDOW_FUTURE_STARTS = Gauge(
    'omi_batch_pipeline_privacy_post_window_future_starts',
    'Delayed erasure jobs with a start more than ten minutes in the future',
)
POST_WINDOW_FUTURE_STARTS.set(float('nan'))
POST_WINDOW_FUTURE_STARTS_OBSERVED_AT = Gauge(
    'omi_batch_pipeline_privacy_post_window_future_starts_observed_at_seconds',
    'Unix time of the last successful count of delayed erasure jobs with future starts',
)
POST_WINDOW_OVERDUE = Gauge(
    'omi_batch_pipeline_privacy_post_window_overdue_seconds',
    'How far the oldest delayed conversation erasure is past its planned time, 0 when none is; '
    'people under a legal hold are left out',
)
POST_WINDOW_OVERDUE_OBSERVED_AT = Gauge(
    'omi_batch_pipeline_privacy_post_window_overdue_observed_at_seconds',
    'Unix time at which this replica last measured the oldest delayed conversation erasure',
)
# Late-sweep readback (SCA-6348). The FSR leader's reconcile tick publishes these
# with a paired observation time, so a stale replica's values can be excluded.
POST_WINDOW_OUTCOMES = Counter(
    'omi_batch_pipeline_privacy_post_window_outcomes_total',
    'Delayed privacy intent step outcomes by stage',
    ['stage', 'outcome'],
)
PROOF_PROGRESS = ('superseded', 'scope_verified', 'proof_unresolved')
EXECUTION_PROGRESS = ('completed', 'superseded')
for _outcome in PROOF_PROGRESS:
    POST_WINDOW_OUTCOMES.labels('proof', _outcome)
for _outcome in EXECUTION_PROGRESS:
    POST_WINDOW_OUTCOMES.labels('execution', _outcome)
POST_WINDOW_PROOF_DUE = Gauge(
    'omi_batch_pipeline_privacy_post_window_proof_due',
    'Exact count of late-sweep intents with due_at <= now',
)
POST_WINDOW_EXECUTION_DUE = Gauge(
    'omi_batch_pipeline_privacy_post_window_execution_due',
    'Exact count of late-sweep intents with execute_at <= now',
)
POST_WINDOW_PROOF_OLDEST_AGE = Gauge(
    'omi_batch_pipeline_privacy_post_window_proof_oldest_due_age_seconds',
    'Age of the oldest due late-sweep proof (now - due_at), 0 when none is due',
)
POST_WINDOW_EXECUTION_OLDEST_AGE = Gauge(
    'omi_batch_pipeline_privacy_post_window_execution_oldest_due_age_seconds',
    'Age of the oldest due late-sweep execution (now - execute_at), 0 when none is due',
)
POST_WINDOW_ACCOUNT_DELETED_OLDEST_AGE = Gauge(
    'omi_batch_pipeline_privacy_post_window_account_deleted_oldest_age_seconds',
    'Age since commit of the oldest pending account_deleted late-sweep intent, 0 when none',
)
POST_WINDOW_UNRESOLVED_PROOFS = Gauge(
    'omi_batch_pipeline_privacy_post_window_unresolved_proofs',
    'Late-sweep intents parked because their commit-time scope cannot be proven',
)
POST_WINDOW_CENSUS_OBSERVED_AT = Gauge(
    'omi_batch_pipeline_privacy_post_window_census_observed_at_seconds',
    'Unix time of the last successful late-sweep census by this replica',
)


ORIGINAL_DECISIONS = Counter('omi_sync_original_cleanup_total', 'Archive cleanup decisions', ['outcome'])
for _outcome in (
    'opened',
    'shared',
    'erased',
    'lookup_limit',
    'incomplete',
    'legacy',
    'uncertain',
    'file_retry',
    'unknown_destination',
):
    ORIGINAL_DECISIONS.labels(_outcome)
UNCERTAIN_FILES = Gauge(
    'omi_sync_original_uncertain_files', 'Reviewed versions with uncertain lists and all known owners gone', ['state']
)
UNCERTAIN_AGE = Gauge('omi_sync_original_uncertain_oldest_seconds', 'Oldest such version in seconds', ['state'])
ORIGINAL_STOCK = Gauge('omi_sync_original_cleanup_records', 'Archive cleanup records', ['state'])
# Nearly every upload has found its conversations by then. An older record stays owed and counts as overdue.
ORIGINAL_OPEN_LIMIT = 15 * 86400
ORIGINAL_AGE = Gauge('omi_sync_original_cleanup_oldest_seconds', 'Oldest open archive cleanup age')
# What an owner's delete still owes: ``waiting`` for the links of an original or for the end of the pause, ``held`` by a
# legal hold, or ``unresolved`` when the owed source has no provable destination.
ORIGINALS_OWED = Gauge('omi_sync_originals_owed_records', 'Archive obligations by review state', ['why'])
ORIGINALS_OWED_AGE = Gauge('omi_sync_originals_owed_oldest_seconds', 'Oldest of them', ['why'])


SESSION_AUDIO_PURGE_PASSES = Counter(
    'omi_go_session_audio_purge_passes_total',
    'Audio dispatcher passes by overdue work, scan failure, incomplete shared review or clear result',
    ['result'],
)
for _result in ('clear', 'overdue', 'error', 'incomplete'):
    SESSION_AUDIO_PURGE_PASSES.labels(_result)


def withdraw_originals() -> None:
    """Retire samples when another process owns the dispatcher."""
    UNCERTAIN_FILES.clear()
    UNCERTAIN_AGE.clear()
    ORIGINALS_OWED.clear()
    ORIGINALS_OWED_AGE.clear()


def _merge_cleanup_unavailable() -> None:
    # Publish invalid samples even in multiprocess mode. A failed read cannot clear the queue.
    for gauge in (ORIGINALS_OWED_AGE, ORIGINALS_OWED):
        gauge.labels('merge_cleanup').set(float('nan'))
        gauge.labels('merge_owner_deleted').set(float('nan'))
        gauge.labels('merge_result_missing').set(float('nan'))


def observe_merge_cleanup(client, now) -> None:
    """Only unfinished source reviews carry this timestamp. Read the initial review time independently of the next check."""
    from database import conversation_finalization_schema as schema

    def measure(field):
        pending = client.collection(schema.FINALIZATION_JOBS_COLLECTION).order_by(field)
        first = next(iter(pending.select([field]).limit(1).stream(timeout=5, retry=None)), None)
        if first is None:
            return 0, 0
        age = max(0, (now - first.get(field)).total_seconds())
        return age, pending.count().get(timeout=5, retry=None)[0][0].value

    try:
        all_work = measure(schema.MERGE_CLEANUP_OWED_AT)
        deleted = measure(schema.MERGE_OWNER_DELETED_AT) if all_work[1] else (0, 0)
        absent = measure(schema.MERGE_RESULT_MISSING_AT) if all_work[1] else (0, 0)
        for reason, (age, count) in [
            ('merge_cleanup', all_work),
            ('merge_owner_deleted', deleted),
            ('merge_result_missing', absent),
        ]:
            ORIGINALS_OWED_AGE.labels(reason).set(age)
            ORIGINALS_OWED.labels(reason).set(count)
    except Exception:
        _merge_cleanup_unavailable()
        logger.warning('event=merge_source_review outcome=census_failed')


def observe_session_audio_overdue(collection, now) -> None:
    # Imported here: this module loads with routers that never run the check.
    from google.cloud.firestore_v1.base_query import FieldFilter

    result = 'error'
    try:
        overdue = False
        for field in ('overdue_at', 'original_overdue_at'):
            late = collection.where(filter=FieldFilter(field, '<=', now)).limit(1)
            overdue |= bool(list(late.stream(timeout=5, retry=None)))
        active = collection.order_by('original_open')
        oldest = next(iter(active.limit(1).stream(timeout=5, retry=None)), None)
        age = (now - oldest.get('original_open')).total_seconds() if oldest else 0
        ORIGINAL_AGE.set(max(0, age))
        overdue |= age >= ORIGINAL_OPEN_LIMIT
        shared = collection.where(filter=FieldFilter('last_outcome', '==', 'shared'))
        for label, query in [('open', active), ('shared', shared)]:
            ORIGINAL_STOCK.labels(label).set(query.count().get(timeout=5, retry=None)[0][0].value)
        for why, field in [
            ('waiting', 'original_open'),
            ('held', 'original_held'),
            ('unresolved', 'original_unresolved_at'),
            ('merged', 'original_review_due_at'),
        ]:
            owed = collection.order_by(field)
            first = next(iter(owed.limit(1).stream(timeout=5, retry=None)), None)
            ORIGINALS_OWED_AGE.labels(why).set(max(0, (now - first.get(field)).total_seconds()) if first else 0)
            ORIGINALS_OWED.labels(why).set(owed.count().get(timeout=5, retry=None)[0][0].value)
        uncertain = collection.order_by('uncertain_oldest').limit(1)
        first = next(iter(uncertain.stream(timeout=5, retry=None)), None)
        count = (
            collection.order_by('uncertain_count').sum('uncertain_count').get(timeout=5, retry=None)[0][0].value
            if first
            else 0
        )
        UNCERTAIN_FILES.labels('reviewed').set(count)
        UNCERTAIN_AGE.labels('reviewed').set(
            max(0, (now - first.get('uncertain_oldest')).total_seconds()) if first else 0
        )
        failed = collection.order_by('review_failed').limit(1)
        if overdue:
            result = 'overdue'
        elif next(iter(failed.stream(timeout=5, retry=None)), None) is None:
            incomplete = collection.order_by('review_incomplete').limit(1)
            result = 'incomplete' if next(iter(incomplete.stream(timeout=5, retry=None)), None) else 'clear'
    except Exception as error:  # noqa: BLE001 - a failed count is counted and must not stop the dispatch
        logger.warning('session audio purge check unavailable error_type=%s', type(error).__name__)
    SESSION_AUDIO_PURGE_PASSES.labels(result).inc()


def observe_session_audio_scan_failure() -> None:
    """Count a due-job scan that failed before the overdue check could run."""
    _merge_cleanup_unavailable()
    SESSION_AUDIO_PURGE_PASSES.labels('error').inc()


ERASURE_PASSES = Counter(
    'omi_sync_conversation_erasure_passes_total',
    'Overdue erasure jobs by reason, or scans that are clear, held or failed',
    ['result', 'reason'],
)
for _result in ('clear', 'overdue', 'held', 'error'):
    ERASURE_PASSES.labels(_result, 'other')
ERASURE_PASSES.labels('overdue', 'held_merge')
ERASURE_PASSES.labels('overdue', 'hop_limit')
# A runner starts within 15 minutes of a delete and tries again every 10. After three hours about 16 tries have failed.
ERASURE_OVERDUE = timedelta(hours=3)
_ERASURE_SCAN = 200


def observe_erasures_overdue(collection, now) -> None:
    """Count each overdue job by reason, or one scan if none is overdue. Age runs from ``accepted_at``, when the delete first owed the erasure or the cut."""
    from google.cloud.firestore_v1.base_query import FieldFilter

    result, reason = 'error', 'other'
    try:
        old = FieldFilter('accepted_at', '<=', now - ERASURE_OVERDUE)
        rows = list(
            collection.where(filter=old).order_by('accepted_at').limit(_ERASURE_SCAN).stream(timeout=5, retry=None)
        )
        outcomes = [(row.to_dict() or {}).get('last_outcome') for row in rows]
        overdue = [outcome for outcome in outcomes if outcome != 'held']
        if overdue:
            for outcome in overdue:
                reason = outcome if outcome in ('held_merge', 'hop_limit') else 'other'
                ERASURE_PASSES.labels('overdue', reason).inc()
            return
        if len(rows) < _ERASURE_SCAN:  # Held ones that fill the scan could hide another.
            result = 'held' if rows else 'clear'
    except Exception as error:  # noqa: BLE001 - a failed count is counted and must not stop the dispatch
        logger.warning('conversation erasure check unavailable error_type=%s', type(error).__name__)
    ERASURE_PASSES.labels(result, reason).inc()


def observe_erasure_scan_failure() -> None:
    """Count a due-job scan that failed before the overdue check could run."""
    _merge_cleanup_unavailable()
    ERASURE_PASSES.labels('error', 'other').inc()


def observe_post_window_pending(collection, schedule_field: str, phase: str) -> None:
    try:
        result = collection.order_by(schedule_field).count().get(timeout=5, retry=None)
        count = result[0][0].value
        # The Firestore SDK decodes zero COUNT through its double-value fallback.
        if not (type(count) is int or (type(count) is float and count.is_integer())) or count < 0:
            raise ValueError('invalid delayed erasure count')
        POST_WINDOW_PENDING.labels(phase).set(count)
        POST_WINDOW_PENDING_OBSERVED_AT.labels(phase).set(time.time())
    except (google_errors.GoogleAPICallError, TimeoutError, IndexError, TypeError, ValueError, AttributeError) as error:
        logger.warning('delayed privacy backlog count unavailable phase=%s error_type=%s', phase, type(error).__name__)


def observe_post_window_future_starts(count: int) -> None:
    POST_WINDOW_FUTURE_STARTS.set(count)
    POST_WINDOW_FUTURE_STARTS_OBSERVED_AT.set(time.time())


def observe_post_window_overdue(seconds: float) -> None:
    POST_WINDOW_OVERDUE.set(max(0.0, seconds))
    POST_WINDOW_OVERDUE_OBSERVED_AT.set(time.time())


ACCOUNT_AUTHORITY_WRITES = Counter(
    'omi_batch_pipeline_account_privacy_writes_total',
    'Committed account authority writes observed by the Firestore interceptor',
    ['writer_class', 'field_group', 'certified'],
)
READS = Counter(
    'privacy_check_reads_total', 'Privacy document reads issued', ['family', 'mode', 'result', 'plan_group']
)
WALKS = Counter('privacy_conversations_walked_total', 'Distinct conversation documents walked per check', ['mode'])
DECISION_MISMATCH = Counter(
    'privacy_decision_mismatch_total', 'Live and candidate privacy decisions disagree', ['family', 'reason']
)
COMPARISONS = Counter(
    'privacy_decision_comparison_total',
    'Live/candidate comparisons with identifier-free cache evidence',
    [
        'family',
        'result',
        'candidate_source',
        'cache_age',
        'token_versions',
        'generation_versions',
        'marker_changed',
        'cache_certification',
    ],
)
SHADOW_CHECKS = Counter('privacy_shadow_checks_total', 'Privacy shadow comparisons', ['family', 'result'])
OWNER_COMPARISONS = Counter(
    'privacy_owner_comparison_total',
    'Owner candidate comparisons by bounded transactional call shape',
    ['shape', 'result', 'candidate_source'],
)
OWNER_SHADOW_ERRORS = Counter(
    'privacy_owner_shadow_error_total',
    'Owner candidate failures by bounded call shape and exception class',
    ['shape', 'error_class'],
)
MEMO_REQUESTS = Counter('privacy_memo_requests_total', 'Candidate decision reuse', ['family', 'result'])
NEGATIVE_LOOKUPS = Counter(
    'privacy_negative_lookup_total',
    'Token-certified NOT_FOUND lookup cache outcomes',
    ['collection', 'mode', 'result'],
)
# A clean first scrape must expose both rollback signals. These zeroes
# establish counter coverage only, never a denominator of completed hits.
for _collection in ('deleted_conversations', 'conversations'):
    NEGATIVE_LOOKUPS.labels(_collection, 'shadow', 'mismatch')
for _family_name in FAMILIES:
    for _reason_name in ('stale_allow', 'stale_block', 'block_reason'):
        DECISION_MISMATCH.labels(_family_name, _reason_name)
TTL_BOUND_SECONDS = 60.0
MEMO_INELIGIBLE = Counter(
    'privacy_memo_ineligible_total',
    'Batch privacy decisions the attempt memo could not certify, by reason and calling module',
    ['reason', 'caller'],
)
# Bounded caller label: the known assert_batch_write_allowed call sites (git grep, 2026-11-05).
_INELIGIBLE_CALLERS = frozenset(
    {
        'database.batch_pipeline_projection',
        'database.batch_pipeline_projection_session',
        'database.batch_pipeline_quarantine_recovery',
        'database.batch_pipeline_recovery',
        'database.batch_pipeline_store',
        'database.batch_voice_evidence',
        'database.jobstore.postgres_store',
        'database.outbox_provider_stt',
        'services.summary_debt_repair',
        'utils.batch_pipeline.record_seal_repair',
        'utils.batch_pipeline.retention',
        'utils.enrichment.custody',
        'utils.enrichment.redrive',
        'utils.sync.retired_handle_ack',
    }
)
_PRIVACY_MODULES = frozenset({'database.batch_pipeline_privacy', 'database.privacy_check_metrics'})
TTL_CACHE = Counter(
    'privacy_ttl_cache_total', '60s-bounded privacy decision reuse (hit, miss, store)', ['family', 'result']
)
CENSUS = Histogram(
    'privacy_session_cycle_operations',
    'Operations in each completed 60 second session interval',
    ['plane', 'family', 'mode', 'kind'],
    buckets=(0, 1, 2, 3, 4, 8, 16, 32, 64, 128, 256),
)

# SCA-3508 site census: zero extra reads. It attributes every batch privacy
# check to the code that asked for it, so step (d) can size check removal.
CHECK_CENSUS = Counter(
    'bpp_check_total',
    'Batch privacy checks by calling site, how the decision was reached, and transactionality',
    ['site', 'class', 'txn'],
)
FULL_WALK_DOCS = Histogram(
    'bpp_full_walk_docs',
    'Non-token authority documents read by one live batch privacy walk, by calling site',
    ['site'],
    buckets=(0, 2, 3, 4, 5, 6, 8, 12, 16, 32, 64, 128, 256, 520),
)
# The batch worker exports only counters from its job children, so the same
# per-walk document count is also kept as a sum (mean = reads / full_walk checks).
FULL_WALK_READS = Counter(
    'bpp_full_walk_reads',
    'Non-token authority documents read by live batch privacy walks, by calling site',
    ['site'],
)
# Frames that only carry a check to its authority, never decide where it comes from.
_CENSUS_PLUMBING = frozenset(
    {
        'database.batch_pipeline_privacy',
        'database.privacy_check_metrics',
        'database.batch_privacy_write_authority',
        'database.batch_privacy_owner_cache',
        'database.batch_pipeline_store',
        'database.batch_pipeline_transaction_attempt',
        'database.firestore_transaction_retry',
        'database.firestore_document_probe',
        'utils.executors',
    }
)
_CENSUS_PLUMBING_PREFIXES = ('google.', 'grpc', 'contextlib', 'functools', 'concurrent.', 'threading', 'asyncio')
_CENSUS_SITE_CAP = 256
_CENSUS_SITES: set[str] = set()
_CENSUS_LOCK = threading.Lock()


@dataclass
class _CensusCheck:
    site: str
    txn: str
    called: bool = False
    walks: int = 0
    partial: int = 0


_CENSUS: ContextVar['_CensusCheck | None'] = ContextVar('bpp_check_census', default=None)


def census_site() -> str:
    """``module:function`` of the first frame outside privacy and store plumbing.

    Static code identity only, never arguments or identifiers. A process keeps
    at most 256 distinct sites; later ones are counted as ``other``.
    """
    current = frame = None
    try:
        current = inspect.currentframe()
        frame = current.f_back if current is not None else None
        for _ in range(48):
            if frame is None:
                return 'other'
            module = frame.f_globals.get('__name__', '') or ''
            if module not in _CENSUS_PLUMBING and not module.startswith(_CENSUS_PLUMBING_PREFIXES):
                site = f'{module}:{frame.f_code.co_name}'
                with _CENSUS_LOCK:
                    if site in _CENSUS_SITES:
                        return site
                    if len(_CENSUS_SITES) < _CENSUS_SITE_CAP:
                        _CENSUS_SITES.add(site)
                        return site
                return 'other'
            frame = frame.f_back
        return 'other'
    except Exception:
        return 'other'
    finally:
        # Break the frame reference cycle so request frames are freed immediately.
        del current, frame


@contextmanager
def census_check(transaction):
    """Count one batch privacy check at its outermost entry; nested entries join it."""
    if _CENSUS.get() is not None:
        yield
        return
    try:
        record = _CensusCheck(census_site(), 'true' if transaction is not None else 'false')
    except Exception:
        yield
        return
    token = _CENSUS.set(record)
    unavailable = False
    try:
        yield
    except BaseException as error:
        unavailable = not _is_privacy_refusal(error)
        raise
    finally:
        _CENSUS.reset(token)
        if record.called or record.walks or record.partial:
            try:
                if unavailable:
                    kind = 'unavailable'
                elif record.walks:
                    kind = 'full_walk'
                elif record.partial:
                    kind = 'partial_walk'
                else:
                    kind = 'token_only'
                CHECK_CENSUS.labels(record.site, kind, record.txn).inc()
            except Exception:
                pass  # Metrics never alter authority.


def _is_privacy_refusal(error) -> bool:
    # Avoid importing the authority module here (it imports this one).
    return type(error).__name__ == 'BatchPrivacyBlocked'


def census_token_check() -> None:
    """Mark the current census record as a check without touching privacy_check_calls_total."""
    record = _CENSUS.get()
    if record is not None:
        record.called = True


def census_walk(docs: int, *, partial: bool = False) -> None:
    """Record one live walk (full or new-id only) and, for a full walk, its non-token reads."""
    try:
        if _MODE.get() != 'live':
            return
        record = _CENSUS.get()
        if record is not None:
            if partial:
                record.partial += 1
            else:
                record.walks += 1
        if not partial:
            site = record.site if record is not None else census_site()
            FULL_WALK_READS.labels(site).inc(docs)
            FULL_WALK_DOCS.labels(site).observe(docs)
    except Exception:
        pass


_MODE: ContextVar[str] = ContextVar('privacy_metrics_mode', default='live')
_READ_CALLER: ContextVar[str | None] = ContextVar('privacy_read_caller', default=None)
_READ_CALLERS = {
    'batch': 'database.batch_pipeline_privacy:read',
    'external': 'database.legal_holds:external_write_fence',
    'tombstone': 'database.conversation_tombstones:is_deleted',
    'deletion_marker': 'database.account_deletion_marker:_s4_read_deletion_status',
}
_SESSION: ContextVar['SessionCensus | None'] = ContextVar('privacy_metrics_session', default=None)
_LOG_LOCK = threading.Lock()
_LOG_AT = {}


# Margin meter: margin_core.segment_rollup / margin-basis.json split.segments.
_PLAN_SEGMENTS: dict[str, str] = {
    PlanType.basic: 'free',
    PlanType.architect: 'paid',
    PlanType.operator: 'paid',
    PlanType.plus: 'paid',
    PlanType.unlimited: 'paid',
    PlanType.unlimited_v2: 'unlimited_v2',
}


def plan_group(plan):
    """Explicit meter allowlist; legacy 'free' follows database.users normalization."""
    if not isinstance(plan, str):
        return 'unattributed'
    return _PLAN_SEGMENTS.get(plan, 'free' if plan == 'free' else 'unattributed')


@dataclass
class _BatchPlan:
    uid: str | None  # Scope identity only; never a metric label.
    group: str
    reads: Counts = field(default_factory=Counts)


_BATCH_PLAN: ContextVar[_BatchPlan | None] = ContextVar('privacy_batch_plan', default=None)


def observe_batch_plan(plan):
    """Consume only the user snapshot the authority walk already needed."""
    holder = _BATCH_PLAN.get()
    if holder is not None:
        holder.group = plan_group(plan)


def with_batch_plan(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        uid = kwargs.get('uid', args[2] if len(args) > 2 else None)
        transaction = kwargs.get('transaction', args[1] if len(args) > 1 else None)
        holder = _BatchPlan(uid, plan_group(current_tier(uid)) if uid is not None else 'unattributed')
        token = _BATCH_PLAN.set(holder)
        try:
            with census_check(transaction):
                return function(*args, **kwargs)
        finally:
            try:
                _BATCH_PLAN.reset(token)
                # At most six counters; a hard kill before exit drops this check's reads.
                for (mode, result), count in holder.reads.items():
                    READS.labels('batch', mode, result, holder.group).inc(count)
            except Exception:
                pass  # Including iteration faults: metrics never alter authority.

    return wrapped


def _plan_label(family, uid):
    holder = _BATCH_PLAN.get() if _family(family) == 'batch' else None
    if holder is not None:
        return holder.group if uid is None or uid == holder.uid else 'unattributed'
    return plan_group(current_tier(uid)) if uid is not None else 'unattributed'


@dataclass
class DecisionEvidence:
    # Private, request-scoped observations. Only closed relations leave compare().
    source: str = 'fresh_read'
    age: float | None = None
    certification: str = 'not_used'
    token_seen: bool = False
    token: object = None
    generation: object = None
    markers: dict = field(default_factory=dict)

    def cached(self, payload, age):
        self.age = age
        try:
            self.markers.update(payload.get('markers', {}))
        except (TypeError, ValueError):
            pass


_EVIDENCE: ContextVar[DecisionEvidence | None] = ContextVar('privacy_comparison_evidence', default=None)


@contextmanager
def evidence_scope(evidence):
    token = _EVIDENCE.set(evidence)
    try:
        yield evidence
    finally:
        _EVIDENCE.reset(token)


def current_evidence():
    return _EVIDENCE.get()


def observe_snapshot(reference, snapshot, family):
    evidence = _EVIDENCE.get()
    if evidence is None:
        return
    try:
        path = reference.path
        parts = path.split('/') if isinstance(path, str) else list(path)
        if parts[0] == 'batch_pipeline_privacy':
            data = snapshot.to_dict() or {}
            evidence.token_seen = True
            evidence.token = token_version(snapshot)
            evidence.generation = data.get('generation', 0)
        elif parts[0] in {'account_deletions', 'legal_hold_deletion_gates'} or (
            family == 'tombstone' and len(parts) == 4 and parts[2] == 'deleted_conversations'
        ):
            data = snapshot.to_dict() or {}
            # Fixed-size private fingerprint: no paths or marker payloads in cache
            # envelopes, logs or labels. Observe revisions AND state/existence.
            revision = getattr(snapshot, 'update_time', None)
            state = (
                snapshot.exists,
                str(revision),
                getattr(revision, 'nanosecond', 0),
                data.get('wipe_status'),
                data.get('state'),
            )
            # Closed keys keep cache metadata bounded to two fingerprints;
            # batch observes the owner erasure marker, not every source row.
            key = parts[0] if parts[0] != 'users' else 'deleted_conversations'
            evidence.markers[key] = hashlib.sha256(repr(state).encode()).hexdigest()
    except Exception:
        pass  # Instrumentation must not change the authoritative read.


def version_relation(left, right):
    if left is None or right is None:
        return 'unavailable'
    return 'same' if left == right else 'changed'


def age_bucket(age):
    if age is None:
        return 'unknown'
    if not isinstance(age, (int, float)) or not 0 <= age < float('inf'):
        return 'unknown'
    for bound, label in ((1, 'lt_1s'), (10, '1_10s'), (30, '10_30s'), (60, '30_60s')):
        if age < bound:
            return label
    return 'expired'


def comparison_labels(live, candidate):
    live, candidate = live or DecisionEvidence(), candidate or DecisionEvidence(source='unknown')
    observed = live.token_seen and candidate.token_seen
    common = live.markers.keys() & candidate.markers.keys()
    changed = (
        'true' if any(live.markers[k] != candidate.markers[k] for k in common) else ('false' if common else 'unknown')
    )
    return (
        (
            candidate.source
            if candidate.source in {'ttl_hit', 'token_hit', 'session_hit', 'owner_hit', 'fresh_read'}
            else 'unknown'
        ),
        age_bucket(candidate.age),
        version_relation(live.token, candidate.token) if observed else 'unknown',
        version_relation(live.generation, candidate.generation) if observed else 'unknown',
        changed,
        (
            candidate.certification
            if candidate.certification in {'matched', 'mismatch', 'unavailable', 'miss'}
            else 'not_used'
        ),
    )


def _family(value):
    return value if value in FAMILIES else 'batch'


def _reason(value):
    return value if value in REASONS else 'unknown'


def _count(family, kind):
    session = _SESSION.get()
    if session is not None:
        with session.lock:
            if not session.closed:
                session.counts[(_family(family), _MODE.get(), kind)] += 1


def decision(family, reason='allow', *, uid=None):
    try:
        CHECKS.labels(_family(family), _MODE.get(), _reason(reason), _plan_label(family, uid)).inc()
    except Exception:
        pass  # Metrics must never alter authority decisions.


def called(family):
    try:
        CALLS.labels(_family(family), _MODE.get()).inc()
        _count(family, 'checks')
        record = _CENSUS.get()
        if record is not None and _family(family) == 'batch':
            record.called = True
    except Exception:
        pass


TTL_KILL = Gauge('privacy_ttl_cache_disabled', '1 when the privacy decision cache kill switch is set or unreadable')
TTL_SWITCH_READS = Counter(
    'privacy_ttl_cache_switch_reads_total', 'Actual privacy kill-switch polls by closed read outcome', ['result']
)


def ttl_kill_state(disabled):
    try:
        TTL_KILL.set(1 if disabled else 0)
    except Exception:
        pass


def ttl_switch_read(result):
    try:
        result = result if result in {'clear', 'disabled', 'error'} else 'error'
        TTL_SWITCH_READS.labels(result).inc()
    except Exception:
        pass


def ttl_result(family, result):
    try:
        result = result if result in {'hit', 'miss', 'store'} else 'miss'
        TTL_CACHE.labels(_family(family), result).inc()
    except Exception:
        pass


def memo_ineligible(reason):
    """Count why a batch decision skipped the attempt memo, attributed to the first non-privacy frame."""
    current = frame = None
    try:
        reason = reason if reason in {'no_attempt', 'no_transaction', 'snapshots'} else 'other'
        caller = 'other'
        current = inspect.currentframe()
        frame = current.f_back if current is not None else None
        for _ in range(8):
            if frame is None:
                break
            module = frame.f_globals.get('__name__', '')
            if module not in _PRIVACY_MODULES:
                caller = module if module in _INELIGIBLE_CALLERS else 'other'
                break
            frame = frame.f_back
        MEMO_INELIGIBLE.labels(reason, caller).inc()
    except Exception:
        pass
    finally:
        # Break the frame reference cycle so request frames are freed immediately.
        del current, frame


def memo_result(family, result):
    try:
        result = result if result in {'hit', 'miss', 'ineligible', 'no_token', 'mint', 'mint_error'} else 'ineligible'
        MEMO_REQUESTS.labels(_family(family), result).inc()
    except Exception:
        pass


def negative_lookup(collection, mode, result):
    try:
        collection = (
            collection if collection in {'account_deletions', 'deleted_conversations', 'conversations'} else 'other'
        )
        mode = 'shadow' if mode == 'shadow' else 'enforce'
        result = (
            result
            if result in {'hit', 'miss', 'mismatch', 'guard_trip', 'guard_unconfirmed', 'guard_fault', 'guard_disabled'}
            else 'miss'
        )
        NEGATIVE_LOOKUPS.labels(collection, mode, result).inc()
    except Exception:
        pass


def read_snapshot(family, reference, *, read_budget=None, uid=None, **kwargs):
    """Count issued reads, including failures, without inspecting paths or payloads."""
    if family == 'batch' and kwargs.get('transaction') is not None and 'field_paths' not in kwargs:
        return transaction_snapshot(
            reference, kwargs['transaction'], lambda: _issue_snapshot_read(family, reference, read_budget, uid, kwargs)
        )
    return _issue_snapshot_read(family, reference, read_budget, uid, kwargs)


def _issue_snapshot_read(family, reference, read_budget, uid, kwargs):
    _count(family, 'reads')
    caller = _READ_CALLERS[_family(family)]
    caller_token = _READ_CALLER.set(caller)
    try:
        if read_budget is not None:
            kwargs.update(timeout=read_budget.timeout(10), retry=None)
        snapshot = reference.get(**kwargs)
    except BaseException:
        forget_disclosure_token()
        _read_result(family, 'error', uid=uid)
        raise
    finally:
        _READ_CALLER.reset(caller_token)
    _read_result(family, 'hit' if snapshot.exists else 'miss', uid=uid)
    observe_snapshot(reference, snapshot, family)
    if kwargs.get('transaction') is None and 'field_paths' not in kwargs:
        offer_disclosure_token(reference, snapshot)
    return snapshot


def current_read_caller():
    """Only the closed names above may override SDK attribution."""
    return _READ_CALLER.get()


def _read_result(family, result, *, uid=None):
    try:
        holder = _BATCH_PLAN.get() if _family(family) == 'batch' else None
        if holder is not None and (uid is None or uid == holder.uid):
            holder.reads[(_MODE.get(), result)] += 1
        else:
            READS.labels(_family(family), _MODE.get(), result, _plan_label(family, uid)).inc()
    except Exception:
        pass


def walked():
    try:
        WALKS.labels(_MODE.get()).inc()
        _count('batch', 'conversations')
    except Exception:
        pass


@contextmanager
def mode_scope(mode):
    token = _MODE.set('shadow' if mode == 'shadow' else 'live')
    try:
        yield
    finally:
        _MODE.reset(token)


def compare(family, live, candidate, *, cached_age=None, live_evidence=None, candidate_evidence=None):
    """Emit only closed labels, never raw versions, paths or exception text.

    TTL is an upper bound, never permission for a stale ALLOW. Version fields
    describe live versus candidate observations, not raw token values. A marker
    change is known only when both sides observed the same marker (including
    a cached observation); token rotation alone does not prove marker change.
    """
    family, live, candidate = _family(family), _reason(live), _reason(candidate)
    mismatch = live != candidate
    try:
        if candidate_evidence is None and cached_age is not None:
            candidate_evidence = DecisionEvidence(age=cached_age)
        labels = comparison_labels(live_evidence, candidate_evidence)
        COMPARISONS.labels(family, 'mismatch' if mismatch else 'match', *labels).inc()
        SHADOW_CHECKS.labels(family, 'mismatch' if mismatch else 'match').inc()
        if mismatch:
            reason = 'stale_allow' if candidate == 'allow' else 'stale_block' if live == 'allow' else 'block_reason'
            DECISION_MISMATCH.labels(family, reason).inc()
            # Preserve at most one fixed-size line per family per minute.
            with _LOG_LOCK:
                now = time.monotonic()
                if now - _LOG_AT.get(family, -60.0) >= 60:
                    _LOG_AT[family] = now
                    logger.warning(
                        'privacy shadow decision_mismatch family=%s reason=%s live=%s candidate=%s '
                        'candidate_source=%s cache_age=%s token_versions=%s generation_versions=%s '
                        'marker_changed=%s cache_certification=%s',
                        family,
                        reason,
                        live,
                        candidate,
                        *labels,
                    )
    except Exception:
        pass


def shadow_error(family):
    try:
        SHADOW_CHECKS.labels(_family(family), 'error').inc()
    except Exception:
        pass


class SessionCensus:
    def __init__(self, plane):
        self.plane = 'pusher' if plane == 'pusher' else 'listen'
        self.counts = Counts()
        self.lock = threading.RLock()
        self.closed = False
        self.memo = PrivacyAttempt()

    def flush(self):
        with self.lock:
            if self.closed:
                return
            counts, self.counts = self.counts, Counts()
        for family in FAMILIES:
            for mode in ('live', 'shadow'):
                for kind in ('checks', 'reads', 'conversations'):
                    try:
                        CENSUS.labels(self.plane, family, mode, kind).observe(counts[(family, mode, kind)])
                    except Exception:
                        pass


def flush_session_census():
    session = _SESSION.get()
    if session is not None:
        session.flush()


def reset_session_census():
    """Start the first full interval after session bootstrap has completed."""
    session = _SESSION.get()
    if session is not None:
        with session.lock:
            session.counts.clear()


def session_memo():
    session = _SESSION.get()
    return session.memo if session is not None and not session.closed else None


async def _pusher_census_ticks(holder, stopped):
    from utils.executors import db_executor, run_blocking

    while not await wait_for_event(stopped, 60):
        try:
            await run_blocking(db_executor, holder.flush)
        except Exception:
            logger.warning('privacy pusher census flush failed')


def _pusher_census_done(task):
    if not task.cancelled() and task.exception() is not None:
        logger.warning('privacy pusher census ticker stopped unexpectedly')


def with_session_census(plane):
    def decorate(function):
        @wraps(function)
        async def wrapped(*args, **kwargs):
            holder = SessionCensus(plane)
            token = _SESSION.set(holder)
            stopped = asyncio.Event()
            ticker = (
                create_named_task(_pusher_census_ticks(holder, stopped), name='privacy:pusher:census')
                if holder.plane == 'pusher'
                else None
            )
            if ticker is not None:
                ticker.add_done_callback(_pusher_census_done)
            try:
                return await function(*args, **kwargs)
            finally:
                try:
                    if ticker is not None:
                        stopped.set()
                        await drain_tasks([ticker], timeout=5.0, label='privacy:pusher:census')
                finally:
                    with holder.lock:
                        holder.closed = True
                        holder.counts.clear()
                        holder.memo.close()
                    _SESSION.reset(token)

        return wrapped

    return decorate


def owner_comparison(shape, result, source):
    """Counts only: evidence that each newly eligible path actually compared."""
    shape = shape if shape in {'attempt', 'no_attempt', 'snapshots'} else 'other'
    result = result if result in {'match', 'mismatch', 'error'} else 'error'
    source = source if source in {'owner_hit', 'fresh_read', 'session_hit', 'ttl_hit'} else 'unknown'
    try:
        OWNER_COMPARISONS.labels(shape, result, source).inc()
    except Exception:
        pass


def owner_shadow_error(shape, error):
    """Classify without exception messages, custom type names, paths or payloads."""
    shape = shape if shape in {'attempt', 'no_attempt', 'snapshots'} else 'other'
    error_class = 'other'
    for kind, label in (
        (google_errors.DeadlineExceeded, 'deadline_exceeded'),
        (google_errors.Aborted, 'aborted'),
        (google_errors.FailedPrecondition, 'failed_precondition'),
        (google_errors.PermissionDenied, 'permission_denied'),
        (google_errors.ResourceExhausted, 'resource_exhausted'),
        (google_errors.ServiceUnavailable, 'service_unavailable'),
        (google_errors.InvalidArgument, 'invalid_argument'),
        (TimeoutError, 'timeout'),
        (ValueError, 'value_error'),
        (TypeError, 'type_error'),
        (ArtifactReadLimit, 'artifact_read_limit'),
        (RuntimeError, 'runtime_error'),
    ):
        if isinstance(error, kind):
            error_class = label
            break
    try:
        OWNER_SHADOW_ERRORS.labels(shape, error_class).inc()
    except Exception:
        pass
