"""Read-only monitoring of account deletions: overdue requests and leftovers after a completed wipe.

Owns the T+0 check that follows a wipe, the T+7 recheck and the overdue alarm. Constraint: lists
names and counts only, never opens or changes user data, and never logs a raw account id.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
import os
import time
from typing import Any, Callable

from database import account_deletion_recheck as recheck_db
from database import vector_db
from database._client import get_data_plane_firestore_client
from database.batch_pipeline_privacy import privacy_owner_key
from database.pinecone_partition_state import PartitionKey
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
_RECHECK_STALLED_AFTER = timedelta(days=2)


def _offline() -> bool:
    stage = os.getenv('OMI_ENV_STAGE', '').strip().lower()
    return stage in {'local', 'offline'} or os.getenv('PROVIDER_MODE', '').strip().lower() == 'offline'


def _storage_targets(uid: str, *, include_expiring: bool) -> list[tuple[str, tuple[str, ...]]]:
    """Every configured place the wipe purges; batch staging expires on its own, so only T+7 expects it empty."""
    targets: list[tuple[str | None, tuple[str, ...]]] = [
        *storage_util.owner_storage_targets(uid),
        (storage_util.conversation_recordings_bucket(), (f'{uid}/',)),
        *frame_request_owner_targets(uid),
    ]
    if include_expiring:
        stage = os.getenv('OMI_ENV_STAGE', '').strip().lower()
        staging_prefix = f'batch-pipeline/batch_pipeline_{stage}/owners/{privacy_owner_key(uid)}/'
        targets.append(((os.getenv('BUCKET_BATCH_PIPELINE') or '').strip() or None, (staging_prefix,)))
    return [(bucket, prefixes) for bucket, prefixes in targets if bucket]


def _check_firestore(uid: str, client: Any) -> tuple[bool, list[str]]:
    user_ref = client.collection('users').document(uid)
    # list_documents also returns a deleted parent that still has nested rows.
    nonempty = [sub.id for sub in user_ref.collections() if any(True for _ in sub.list_documents(page_size=1))]
    return bool(user_ref.get().exists), sorted(nonempty)


def _check_storage(uid: str, *, include_expiring: bool) -> tuple[list[str], list[str], list[str]]:
    """Return (checked, nonempty, unreadable) bucket names; one unreadable bucket does not hide the others."""
    if _offline():
        return [], [], []
    gcs = getattr(storage_util, '_get_storage_client')()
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
                    prefix=prefix, versions=True, max_results=None if shared_name else 1
                )
                if any(not shared_name or owner_of(blob.name) == uid for blob in blobs):
                    nonempty.add(name)
                    break
        except Exception as exc:
            unreadable.add(f'gcs:{name}:{type(exc).__name__}')
    return sorted(checked), sorted(nonempty), sorted(unreadable)


def _check_vectors(uid: str, *, sleep: Callable[[float], None] = time.sleep) -> list[str]:
    """Namespaces that still answer for this owner, in the shared and the partitioned copy of each family."""
    if _offline():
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


def verify_account_deletion(
    uid: str, *, include_expiring: bool = False, firestore_client: Any = None, now: datetime | None = None
) -> dict[str, Any]:
    """Look for leftovers of a deleted account. ``clean`` needs every store to be readable and empty."""
    client = firestore_client if firestore_client is not None else get_data_plane_firestore_client()
    errors: list[str] = []
    root_exists, subcollections, vectors = False, list[str](), list[str]()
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
    residual = bool(root_exists or subcollections or buckets or vectors)
    return {
        'checked_at': now or datetime.now(timezone.utc),
        'clean': not residual and not errors,
        'residual': residual,
        'firestore_root_exists': root_exists,
        'firestore_subcollections': subcollections,
        'gcs_buckets_checked': checked,
        'gcs_nonempty_buckets': buckets,
        'vector_nonempty_namespaces': vectors,
        'probe_errors': errors,
    }


def _log_failure(stage: str, uid: str, result: dict[str, Any]) -> None:
    logger.error(
        'event=account_deletion_recheck_failed stage=%s owner_hash=%s firestore_root=%s '
        'firestore_subcollections=%d gcs_buckets=%d vector_namespaces=%d probe_errors=%d',
        stage,
        privacy_owner_key(uid)[:12],
        str(result['firestore_root_exists']).lower(),
        len(result['firestore_subcollections']),
        len(result['gcs_nonempty_buckets']),
        len(result['vector_nonempty_namespaces']),
        len(result['probe_errors']),
    )


def run_t0_check(uid: str, *, firestore_client: Any = None, now: datetime | None = None) -> None:
    """Check right after a completed wipe and arm the T+7 recheck. Never changes the wipe's outcome."""
    try:
        result = verify_account_deletion(uid, firestore_client=firestore_client, now=now)
        recheck_db.record_t0_recheck(uid, result, firestore_client=firestore_client, now=now)
        if not result['clean']:
            _log_failure('t0', uid, result)
    except Exception as exc:
        logger.error('event=account_deletion_recheck_failed stage=t0 error_type=%s', type(exc).__name__)


def run_due_t7_checks(limit: int = 25, *, firestore_client: Any = None, now: datetime | None = None) -> dict[str, int]:
    """Recheck deletions completed a week ago and record each outcome."""
    ts = now or datetime.now(timezone.utc)
    summary = {'clean': 0, 'residual_found': 0, 'probe_error': 0, 'pending': 0, 'skipped': 0, 'missing': 0}
    rows = recheck_db.list_due_t7_rechecks(limit=limit, firestore_client=firestore_client, now=ts)
    if rows and ts - rows[0]['post_delete_t7_due_at'] > _RECHECK_STALLED_AFTER:
        logger.error('event=account_deletion_recheck_failed stage=t7_stalled due=%d', len(rows))
    for row in rows:
        uid = row['uid']
        expected = set((row.get('post_delete_t0_check') or {}).get('gcs_buckets_checked') or ())
        if not _offline() and not expected <= {name for name, _ in _storage_targets(uid, include_expiring=True)}:
            # This service is not configured for every bucket T+0 read; the next timer owner may be.
            summary['skipped'] += 1
            continue
        try:
            result = verify_account_deletion(uid, include_expiring=True, firestore_client=firestore_client, now=ts)
            outcome = recheck_db.record_t7_recheck(uid, result, firestore_client=firestore_client, now=ts)
        except Exception as exc:
            logger.error('event=account_deletion_recheck_failed stage=t7 error_type=%s', type(exc).__name__)
            continue
        summary[outcome] += 1
        if outcome in (recheck_db.RECHECK_STATUS_RESIDUAL, recheck_db.RECHECK_STATUS_ERROR):
            _log_failure('t7', uid, result)
    return summary


def report_overdue_deletions(*, firestore_client: Any = None, now: datetime | None = None) -> None:
    """Log one alarm line per kind of unfinished deletion that is past the limit."""
    found = recheck_db.scan_overdue_deletions(firestore_client=firestore_client, now=now)
    for kind in ('active', 'blocked', 'undated'):
        if count := getattr(found, kind):
            logger.error(
                'event=account_deletion_overdue kind=%s count=%d oldest_age_days=%d',
                kind,
                count,
                found.oldest_age_days.get(kind, 0),
            )


def run_monitoring_pass() -> None:
    """One timer pass. Each part fails on its own and loudly, so a broken monitor is an alert too."""
    for part, run in (('overdue', report_overdue_deletions), ('t7', run_due_t7_checks)):
        try:
            run()
        except Exception as exc:
            logger.error(
                'event=account_deletion_recheck_failed stage=monitor_%s error_type=%s', part, type(exc).__name__
            )
