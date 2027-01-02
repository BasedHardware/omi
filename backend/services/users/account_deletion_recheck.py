"""Read-only monitoring of account deletions: overdue requests and leftovers after a completed wipe.

Owns the T+0 check that follows a wipe, the T+7 recheck and the overdue alarm. Constraint: lists
names and counts only, never opens or changes user data, and never logs a raw account id.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
import os
import re
import time
from typing import Any, Callable

from firebase_admin import auth as firebase_auth

from config.llm_spend import pinecone_enabled
from database import account_deletion_ledger
from database import account_deletion_recheck as recheck_db
from database import account_redis_keys
from database.account_deletion_plugin_holdback import (
    PluginHoldbackReadError,
    log_plugin_holdback_unavailable,
    verify_global_plugin_holdback_store,
)
from database.account_deletion_transitions import reopen_user_deletion_wipe
from database import vector_db
from database._client import get_data_plane_firestore_client
from database.batch_pipeline_privacy import privacy_owner_key
from database.llm_gateway_accounting import attempts_ttl_enabled
from database.owner_data_registry import remaining_owner_records
from database.pinecone_partition_state import PartitionKey
from utils import stripe as stripe_utils
from utils.other import storage as storage_util
from utils.retrieval.frame_request_storage import frame_request_owner_targets

logger = logging.getLogger(__name__)

_VECTOR_FAMILIES = (
    'ns1',
    vector_db.MEMORIES_NAMESPACE,
    vector_db.SCREEN_ACTIVITY_NAMESPACE,
    vector_db.ACTION_ITEMS_NAMESPACE,
    vector_db.X_POSTS_NAMESPACE,
    vector_db.TRANSCRIPT_CHUNKS_NAMESPACE,
    vector_db.WORKSTREAM_ASSOCIATION_NAMESPACE,
)
_VECTOR_SETTLE_SECONDS = 5.0
_GCS_LIST_TIMEOUT_SECONDS = 15.0
_T7_PASS_BUDGET_SECONDS = 60.0
_T7_LEDGER_OWNER_SECONDS = 5.0
# Shorter than the 3600s alert alignment window so an active overdue incident does not flap open/closed.
_OVERDUE_SCAN_INTERVAL_SECONDS = 3000.0
_HOLDBACK_HEALTH_SCAN_INTERVAL_SECONDS = 3000.0
_HOLDBACK_HEALTH_FLEET_COOLDOWN_PREFIX = 'omi:account_deletion:plugin_holdback_health:cooldown'
_RECHECK_STALLED_AFTER = timedelta(days=2)
_PENDING_RESIDUAL_ALERT_AFTER = timedelta(hours=24)
_last_overdue_scan_at: float | None = None
_last_holdback_health_scan_at: float | None = None


def _offline() -> bool:
    stage = os.getenv('OMI_ENV_STAGE', '').strip().lower()
    return stage in {'local', 'offline'} or os.getenv('PROVIDER_MODE', '').strip().lower() == 'offline'


def _storage_targets(uid: str, *, include_expiring: bool) -> list[tuple[str, tuple[str, ...]]]:
    """Every configured place the wipe purges; expiring session-staging is expected empty a week later."""
    targets: list[tuple[str | None, tuple[str, ...]]] = [
        *storage_util.owner_storage_targets(uid),
        (storage_util.conversation_recordings_bucket(), (f'{uid}/',)),
        *frame_request_owner_targets(uid),
    ]
    stage = os.getenv('OMI_ENV_STAGE', '').strip().lower()
    batch_bucket = (os.getenv('BUCKET_BATCH_PIPELINE') or '').strip() or None
    if batch_bucket and stage:
        owner = privacy_owner_key(uid)
        batch_prefixes = [
            f'batch-pipeline/batch_pipeline_{stage}/owners/{owner}/',
            f'batch-pipeline/batch_pipeline_{stage}/session-held/owners/{owner}/',
        ]
        if include_expiring:
            batch_prefixes.append(f'batch-pipeline/batch_pipeline_{stage}/session-staging/owners/{owner}/')
        targets.append((batch_bucket, tuple(batch_prefixes)))
    return [(bucket, prefixes) for bucket, prefixes in targets if bucket]


def _check_firestore(uid: str, client: Any) -> tuple[bool, list[str]]:
    user_ref = client.collection('users').document(uid)
    # list_documents also returns a deleted parent that still has nested rows.
    nonempty = [sub.id for sub in user_ref.collections() if any(True for _ in sub.list_documents(page_size=1))]
    nonempty += [f'/{name}' for name in remaining_owner_records(uid, client)]
    return bool(user_ref.get().exists), sorted(nonempty)


def _check_storage(uid: str, *, include_expiring: bool) -> tuple[list[str], list[str], list[str]]:
    """Return (checked, nonempty, unreadable) bucket names; one unreadable bucket does not hide the others."""
    if _offline():
        return [], [], []
    try:
        gcs = getattr(storage_util, '_get_storage_client')()
    except Exception as exc:
        return [], [], [f'gcs:client:{type(exc).__name__}']
    owner_of = getattr(storage_util, '_owner_uid_from_sync_path')
    checked: set[str] = set()
    nonempty: set[str] = set()
    unreadable: set[str] = set()
    for name, prefixes in _storage_targets(uid, include_expiring=include_expiring):
        checked.add(name)
        try:
            for prefix in prefixes:
                shared_name = prefix == f'/tmp/{uid}_'  # a longer account id can share this prefix
                blobs = gcs.bucket(name).list_blobs(
                    prefix=prefix,
                    versions=True,
                    max_results=None if shared_name else 1,
                    timeout=_GCS_LIST_TIMEOUT_SECONDS,
                )
                if any(not shared_name or owner_of(blob.name) == uid for blob in blobs):
                    nonempty.add(name)
                    break
        except Exception as exc:
            unreadable.add(f'gcs:{name}:{type(exc).__name__}')
    return sorted(checked), sorted(nonempty), sorted(unreadable)


def _check_vectors(uid: str, *, sleep: Callable[[float], None] = time.sleep) -> list[str]:
    """Namespaces that still answer for this owner, in the shared and the partitioned copy of each family."""
    # Pinecone Exit: with the switch off nothing reads the index, so it is not probed.
    if _offline() or not pinecone_enabled():
        return []
    index, index_name = vector_db.index, os.getenv('PINECONE_INDEX_NAME')
    if index is None or not index_name:
        raise RuntimeError('vector index is not configured')
    stats = index.describe_index_stats()
    dimension = stats['dimension'] if isinstance(stats, dict) else stats.dimension
    probe = [1.0] + [0.0] * (int(dimension) - 1)

    def has_rows(namespace: str) -> bool:
        found = index.query(namespace=namespace, vector=probe, filter={'uid': uid}, top_k=1, include_metadata=False)
        return bool(found.get('matches') if isinstance(found, dict) else found.matches)

    namespaces = [
        namespace
        for family in _VECTOR_FAMILIES
        for namespace in (family, PartitionKey(index_name, family, uid).partition_namespace)
    ]
    hits = [namespace for namespace in namespaces if has_rows(namespace)]
    if hits:
        # The index is eventually consistent: ask again before calling a just-deleted row a leftover.
        sleep(_VECTOR_SETTLE_SECONDS)
        hits = [namespace for namespace in hits if has_rows(namespace)]
    return sorted(hits)


def _check_search_indexes(uid: str) -> tuple[list[str], list[str]]:
    """The indexes that still answer for this owner, and the ones that could not be asked."""
    if _offline():
        return [], []
    from utils.conversations.typesense_index import user_has_indexed_conversations  # lazy, as in the wipe's own purge
    from utils.memory.atom_keyword_index import user_has_indexed_memories

    probes = {'conversations': user_has_indexed_conversations, 'memories': user_has_indexed_memories}
    nonempty, unreadable = list[str](), list[str]()
    for name, still_indexed in probes.items():
        try:
            if still_indexed(uid):
                nonempty.append(name)
        except Exception as exc:
            unreadable.append(f'search_index:{name}:{type(exc).__name__}')
    return nonempty, unreadable


def _check_redis(uid: str) -> list[str]:
    if _offline():
        return []
    return account_redis_keys.remaining_account_keys(uid, bought_app_ids=stripe_utils.find_bought_app_ids(uid))


def verify_account_deletion(
    uid: str, *, include_expiring: bool = False, firestore_client: Any = None, now: datetime | None = None
) -> dict[str, Any]:
    """Look for leftovers of a deleted account. ``clean`` needs every store to be readable and empty."""
    client = firestore_client if firestore_client is not None else get_data_plane_firestore_client()
    errors: list[str] = []
    root_exists, subcollections, vectors, redis_keys = False, list[str](), list[str](), list[str]()
    try:
        root_exists, subcollections = _check_firestore(uid, client)
    except Exception as exc:
        errors.append(f'firestore:{type(exc).__name__}')
    checked, buckets, unreadable = _check_storage(uid, include_expiring=include_expiring)
    errors.extend(unreadable)
    try:
        vectors = _check_vectors(uid)
    except Exception as exc:
        errors.append(f'vectors:{type(exc).__name__}')
    indexes, unasked = _check_search_indexes(uid)
    errors.extend(unasked)
    try:
        redis_keys = _check_redis(uid)
    except Exception as exc:
        errors.append(f'redis:{type(exc).__name__}')
    residual = bool(root_exists or subcollections or buckets or vectors or indexes or redis_keys)
    return {
        'checked_at': now or datetime.now(timezone.utc),
        'clean': not residual and not errors,
        'residual': residual,
        'firestore_root_exists': root_exists,
        'firestore_subcollections': subcollections,
        'gcs_buckets_checked': checked,
        'gcs_nonempty_buckets': buckets,
        'vector_nonempty_namespaces': vectors,
        'search_nonempty_indexes': indexes,
        'redis_keys': redis_keys,
        'probe_errors': errors,
    }


def _log_failure(stage: str, uid: str, result: dict[str, Any]) -> None:
    logger.error(
        'event=account_deletion_recheck_failed stage=%s owner_hash=%s firestore_root=%s '
        'firestore_subcollections=%d gcs_buckets=%d vector_namespaces=%d search_indexes=%d redis_keys=%d '
        'probe_errors=%d',
        stage,
        privacy_owner_key(uid)[:12],
        str(result['firestore_root_exists']).lower(),
        len(result['firestore_subcollections']),
        len(result['gcs_nonempty_buckets']),
        len(result['vector_nonempty_namespaces']),
        len(result['search_nonempty_indexes']),
        len(result['redis_keys']),
        len(result['probe_errors']),
    )


def sign_in_exists(uid: str) -> bool:
    try:
        firebase_auth.get_user(uid)
    except firebase_auth.UserNotFoundError:
        return False
    return True


def run_t0_check(uid: str, *, firestore_client: Any = None, now: datetime | None = None) -> None:
    """Check right after a completed wipe; completion already armed T+7. Never changes the wipe's outcome."""
    try:
        result = verify_account_deletion(uid, firestore_client=firestore_client, now=now)
        recheck_db.record_t0_recheck(uid, result, firestore_client=firestore_client, now=now)
        if not result['clean']:
            _log_failure('t0', uid, result)
    except Exception as exc:
        logger.error('event=account_deletion_recheck_failed stage=t0 error_type=%s', type(exc).__name__)


def _t7_first_due_at(row: dict[str, Any]) -> datetime | None:
    completed_at = row.get('wipe_completed_at')
    if recheck_db.is_aware_datetime(completed_at):
        return completed_at + recheck_db.POST_DELETE_RECHECK_DELAY
    due_at = row.get('post_delete_t7_due_at')
    if recheck_db.is_aware_datetime(due_at):
        return due_at
    return None


def _check_gateway_ledger(
    row: dict[str, Any], result: dict[str, Any], client: Any, remaining_seconds: Callable[[], float], now: datetime
) -> dict[str, Any] | None:
    # Always start at the head of a new completion, independently of where the wipe stopped.
    progress = account_deletion_ledger.LedgerProbe()
    cursor = row.get('post_delete_t7_ledger_cursor')
    if (
        isinstance(cursor, dict)
        and cursor.get('job_id') == row['wipe_job_id']
        and cursor.get('completed_at') == row['wipe_completed_at']
        and isinstance(cursor.get('after'), str)
        and cursor['after']
        and '/' not in cursor['after']
        and recheck_db.is_aware_datetime(cursor.get('earliest_expiry'))
    ):
        progress = account_deletion_ledger.LedgerProbe(cursor['after'], cursor['earliest_expiry'])
    try:
        leftovers, retained = account_deletion_ledger.probe_gateway_ledger(
            row['uid'], firestore_client=client, remaining_seconds=remaining_seconds, now=now, progress=progress
        )
    except account_deletion_ledger.LedgerBudgetReached:
        result['clean'] = False
        return {'after': progress.after, 'earliest_expiry': progress.earliest_expiry}
    except Exception as exc:
        result['probe_errors'].append(f'gateway_ledger:{type(exc).__name__}')
        result['clean'] = False
        return
    if leftovers:
        result['firestore_subcollections'].extend(leftovers)
        result['residual'] = True
        result['clean'] = False
    elif retained:
        result['clean'] = False
        result['gateway_ledger_retention'] = (
            recheck_db.RECHECK_STATUS_EXPIRING if attempts_ttl_enabled() else recheck_db.RECHECK_STATUS_TTL_OFF
        )


def run_due_t7_checks(
    limit: int = 25,
    *,
    firestore_client: Any = None,
    now: datetime | None = None,
    budget_seconds: float = _T7_PASS_BUDGET_SECONDS,
    monotonic: Callable[[], float] = time.monotonic,
) -> dict[str, int]:
    """Recheck deletions completed a week ago and record each outcome within the pass budget."""
    ts = now or datetime.now(timezone.utc)
    deadline = monotonic() + budget_seconds
    summary = {'clean': 0, 'residual_found': 0, 'probe_error': 0, 'pending': 0, 'skipped': 0, 'missing': 0}
    rows = recheck_db.list_due_t7_rechecks(limit=limit, firestore_client=firestore_client, now=ts)
    # Like the other counters this covers the selected page, including outstanding rows
    # we cannot reach within the pass budget. Never infer a residual from a probe error alone.
    pending_residuals = {
        row['uid']: since
        for row in rows
        if row.get('post_delete_t7_status') == recheck_db.RECHECK_STATUS_PENDING
        and recheck_db.is_aware_datetime(since := row.get('post_delete_t7_pending_residual_since'))
    }
    stalled = sum(
        1
        for row in rows
        if (first_due := _t7_first_due_at(row)) is not None and ts - first_due > _RECHECK_STALLED_AFTER
    )
    if stalled:
        logger.error('event=account_deletion_recheck_failed stage=t7_stalled due=%d', stalled)
    for index, row in enumerate(rows):
        if monotonic() >= deadline:
            break
        uid = row['uid']
        raw_expected = (row.get('post_delete_t0_check') or {}).get('gcs_buckets_checked') or ()
        expected: set[str] = {str(name) for name in raw_expected}
        configured = {name for name, _ in _storage_targets(uid, include_expiring=True)}
        missing_buckets: list[str] = [] if _offline() else sorted(expected - configured)
        first_due = _t7_first_due_at(row)
        row_stalled = first_due is not None and ts - first_due > _RECHECK_STALLED_AFTER
        if missing_buckets and not row_stalled:
            # This service is not configured for every bucket T+0 read; defer briefly so newer rows are not starved.
            try:
                recheck_db.defer_t7_recheck(
                    uid, retry_at=ts + recheck_db.RECHECK_SKIP_DELAY, firestore_client=firestore_client
                )
            except Exception as exc:
                logger.error('event=account_deletion_recheck_failed stage=t7 error_type=%s', type(exc).__name__)
            summary['skipped'] += 1
            continue
        residual_seen = False
        try:
            result = verify_account_deletion(uid, include_expiring=True, firestore_client=firestore_client, now=ts)
            guard: dict[str, Any] = {}
            progress = None
            if recheck_db.is_ledger_wipe_job(row) and row.get('wipe_status') == 'completed':
                job_id = row.get('wipe_job_id')
                completed_at = row.get('wipe_completed_at')
                if not isinstance(job_id, str) or not job_id or not recheck_db.is_aware_datetime(completed_at):
                    raise RuntimeError('invalid gateway ledger generation')
                ledger_wipe = (job_id, completed_at)
                cursor = row.get('post_delete_t7_ledger_cursor')
                if not recheck_db.matches_ledger_wipe(row, ledger_wipe, cursor):
                    raise RuntimeError('gateway ledger generation changed')
                guard.update(expected_ledger_wipe=ledger_wipe, expected_ledger_cursor=cursor)
                start = monotonic()
                owner_deadline = start + min(_T7_LEDGER_OWNER_SECONDS, (deadline - start) / (len(rows) - index))
                progress = _check_gateway_ledger(
                    row, result, firestore_client, lambda: owner_deadline - monotonic(), ts
                )
            if missing_buckets:
                result = dict(result)
                result['probe_errors'] = sorted(
                    {*result['probe_errors'], *(f'gcs:{name}:unconfigured' for name in missing_buckets)}
                )
                result['clean'] = False
            # Leftovers run the same idempotent wipe again, which ends in a new recheck. Never for an account
            # that can sign in again: the wipe would delete it.
            residual_seen = bool(result['residual'])
            if residual_seen and not sign_in_exists(uid) and reopen_user_deletion_wipe(uid, result, **guard):
                outcome = recheck_db.RECHECK_STATUS_RESIDUAL
            else:
                outcome = recheck_db.record_t7_recheck(
                    uid, result, firestore_client=firestore_client, now=ts, ledger_progress=progress, **guard
                )
        except Exception as exc:
            logger.error('event=account_deletion_recheck_failed stage=t7 error_type=%s', type(exc).__name__)
            try:
                recheck_db.defer_t7_recheck(
                    uid,
                    retry_at=ts + recheck_db.RECHECK_SKIP_DELAY,
                    residual_seen_at=ts if residual_seen else None,
                    firestore_client=firestore_client,
                )
            except Exception:
                pass
            if residual_seen:
                pending_residuals.setdefault(uid, ts)
            continue
        if outcome != recheck_db.RECHECK_STATUS_PENDING:
            pending_residuals.pop(uid, None)
        summary[outcome] = summary.get(outcome, 0) + 1
        if outcome == recheck_db.RECHECK_STATUS_TTL_OFF:
            logger.error('event=account_deletion_recheck_failed stage=t7 reason=retained_ttl_off')
        elif outcome in (recheck_db.RECHECK_STATUS_RESIDUAL, recheck_db.RECHECK_STATUS_ERROR):
            _log_failure('t7', uid, result)
    if pending_residuals:
        age = max(timedelta(0), ts - min(pending_residuals.values()))
        summary['pending_with_residual'] = len(pending_residuals)
        summary['oldest_pending_with_residual_seconds'] = int(age.total_seconds())
        if age > _PENDING_RESIDUAL_ALERT_AFTER:
            logger.error(
                'event=account_deletion_recheck_failed stage=t7_pending_with_residual pending_with_residual=%d oldest_seconds=%d',
                len(pending_residuals),
                int(age.total_seconds()),
            )
        else:
            logger.info(
                'event=account_deletion_recheck_summary stage=t7 pending_with_residual=%d oldest_seconds=%d',
                len(pending_residuals),
                int(age.total_seconds()),
            )
    return summary


def report_overdue_deletions(*, firestore_client: Any = None, now: datetime | None = None) -> None:
    """Log one alarm line per kind of unfinished deletion that is past the limit."""
    found = recheck_db.scan_overdue_deletions(firestore_client=firestore_client, now=now)
    for kind in ('active', 'blocked', 'billing_failed', 'undated'):
        if count := getattr(found, kind):
            logger.error(
                'event=account_deletion_overdue kind=%s count=%d oldest_age_days=%d',
                kind,
                count,
                found.oldest_age_days.get(kind, 0),
            )


def report_plugin_holdback_store_health(*, firestore_client: Any = None) -> bool:
    """Verify the global plugin holdback store integrity and emit an alert event on any outage."""
    if _offline() and firestore_client is None:
        return True
    try:
        verify_global_plugin_holdback_store(firestore_client=firestore_client)
        return True
    except PluginHoldbackReadError as exc:
        log_plugin_holdback_unavailable(
            reason=exc.reason,
            source='monitor',
            error_type=type(exc).__name__,
        )
        return False
    except Exception as exc:
        log_plugin_holdback_unavailable(
            reason='store_read_failed',
            source='monitor',
            error_type=type(exc).__name__,
        )
        return False


def _holdback_health_fleet_cooldown_key() -> str:
    """Scope the fleet cooldown key by stage and GCP project so dev never starves prod on shared Redis."""
    stage = (
        re.sub(r'[^a-z0-9_-]+', '-', (os.getenv('OMI_ENV_STAGE') or 'unknown').strip().lower()).strip('-') or 'unknown'
    )
    project = (
        re.sub(
            r'[^a-z0-9_-]+',
            '-',
            (os.getenv('GOOGLE_CLOUD_PROJECT') or os.getenv('GCLOUD_PROJECT') or 'unknown').strip().lower(),
        ).strip('-')
        or 'unknown'
    )
    return f'{_HOLDBACK_HEALTH_FLEET_COOLDOWN_PREFIX}:{stage}:{project}'


def _claim_holdback_health_fleet_slot(ttl_seconds: int) -> bool:
    """Best-effort fleet-wide cooldown in Redis so leader handoffs do not multiply 17-read store checks.

    Returns True when this process should run the check (either it claimed the fleet slot, or
    running offline / Redis is unavailable so the process falls back to its local 50-minute cap).
    """
    if _offline():
        return True
    try:
        from database.redis_connection import create_bounded_redis_client

        client = create_bounded_redis_client(0.25)
        return bool(client.set(_holdback_health_fleet_cooldown_key(), '1', nx=True, ex=max(1, int(ttl_seconds))))
    except Exception:
        return True


def run_monitoring_pass(*, force_overdue: bool = False, monotonic: Callable[[], float] = time.monotonic) -> None:
    """One timer pass. Each part fails on its own and loudly, so a broken monitor is an alert too."""
    global _last_overdue_scan_at, _last_holdback_health_scan_at
    now_mono = monotonic()
    if (
        force_overdue
        or _last_overdue_scan_at is None
        or now_mono - _last_overdue_scan_at >= _OVERDUE_SCAN_INTERVAL_SECONDS
    ):
        try:
            report_overdue_deletions()
            _last_overdue_scan_at = monotonic()
        except Exception as exc:
            logger.error(
                'event=account_deletion_recheck_failed stage=monitor_overdue error_type=%s', type(exc).__name__
            )
    if (
        force_overdue
        or _last_holdback_health_scan_at is None
        or now_mono - _last_holdback_health_scan_at >= _HOLDBACK_HEALTH_SCAN_INTERVAL_SECONDS
    ):
        # Leave _last_holdback_health_scan_at untouched when another fleet process already holds
        # the Redis cooldown so a leader handoff near TTL expiry re-checks on the next 5m pass
        # (gap <= 3300s < 3600s) instead of stretching to 6000s.
        if force_overdue or _claim_holdback_health_fleet_slot(int(_HOLDBACK_HEALTH_SCAN_INTERVAL_SECONDS)):
            try:
                report_plugin_holdback_store_health()
            except Exception as exc:
                log_plugin_holdback_unavailable(
                    reason='store_read_failed',
                    source='monitor',
                    error_type=type(exc).__name__,
                )
            finally:
                # Throttle both healthy and failing checks to the 50-minute (<1h) window so a
                # sustained outage keeps the 3600s alert open without flooding logs on every 5m pass.
                _last_holdback_health_scan_at = monotonic()
    try:
        run_due_t7_checks()
    except Exception as exc:
        logger.error('event=account_deletion_recheck_failed stage=monitor_t7 error_type=%s', type(exc).__name__)
