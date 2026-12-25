"""X (Twitter) connector: import an account's public posts by name.

There is no X sign-in. The person types a name and confirms the account that was
found; the public timeline lookup then supplies the posts. Every post is stored RAW
under users/{uid}/x_posts (see database/x_posts.py) and mined for memories.
"""

import asyncio
import hashlib
import logging
import re
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from database import users as users_db
from database import x_posts as x_posts_db
from database.account_deletion_marker import account_deletion_blocks_user_work
from database._client import db
from database.vector_db import upsert_x_post_vectors_batch
from models.memories import MemoryDB
from models.memory_contracts import MemoryExtractionError
from utils.llm.memories import extract_memories_from_text
from utils.memory.memory_service import MemoryService
from utils.memory.memory_system import MemorySystem
from utils.memory.promotion_flex import PromotionFlexDeferred, PromotionFlexRunRouter
from utils.observability.fallback import record_fallback
from testing.parity_pack_v0.live_capture import capture_memory_write
from utils.executors import db_executor, run_blocking
from utils import social
from utils.integration_telemetry import (
    IntegrationTelemetryContext,
    X,
    emit_sync_attempted,
    emit_sync_failed,
    emit_sync_succeeded,
)

logger = logging.getLogger(__name__)

INTEGRATION_KEY = 'x'  # users/{uid}/integrations/x
SYNC_SOURCE = 'rapidapi'

X_HANDLE = re.compile(r'[A-Za-z0-9_]{1,15}')

# Lightweight registry of connected users so the periodic sync job can enumerate
# them without a collection-group query/index. Written on connect, removed on
# disconnect.
_REGISTRY_COLLECTION = 'x_connector_users'
_SYNC_JOB_USER_SPACING_SEC = 1.5  # gap between users to stay gentle on X limits

MEMORY_BATCH_CHARS = 8000  # group post text into ~8k-char chunks for extraction
MAX_PENDING_MEMORY_EXTRACTION_POSTS = 200  # bounded incremental replay of durable raw sources


def _register_user(uid: str) -> None:
    try:
        db.collection(_REGISTRY_COLLECTION).document(uid).set(
            {'uid': uid, 'updated_at': datetime.now(timezone.utc)}, merge=True
        )
    except Exception as e:
        logger.warning('x_connector: failed to register user %s for sync (error_type=%s)', uid, type(e).__name__)


def _unregister_user(uid: str) -> None:
    try:
        db.collection(_REGISTRY_COLLECTION).document(uid).delete()
    except Exception as e:
        logger.warning('x_connector: failed to unregister user %s (error_type=%s)', uid, type(e).__name__)


# ----------------------------------------------------------------------------
# Memory extraction + indexing over new raw posts
# ----------------------------------------------------------------------------


def _extract_and_index(
    uid: str,
    posts: List[Dict],
    *,
    llm: Optional[Any] = None,
    result_guard: Optional[Callable[[], None]] = None,
) -> int:
    """Run memory extraction over the given posts (grouped into chunks) and
    vector-index the resulting memories. Returns memories created."""
    if not posts:
        return 0
    chunks: List[Tuple[str, List[str]]] = []
    buf: List[str] = []
    buf_ids: List[str] = []
    size = 0
    for p in posts:
        line = f"{p.get('text', '')} (Posted: {p.get('created_at', '')})"
        if size + len(line) > MEMORY_BATCH_CHARS and buf:
            chunks.append(('\n'.join(buf), buf_ids))
            buf, buf_ids, size = [], [], 0
        buf.append(line)
        if p.get('id'):
            buf_ids.append(str(p['id']))
        size += len(line)
    if buf:
        chunks.append(('\n'.join(buf), buf_ids))

    total = 0
    for chunk, post_ids in chunks:
        try:
            if llm is None:
                extracted = extract_memories_from_text(uid, chunk, 'twitter_tweets')
            else:
                extracted = extract_memories_from_text(
                    uid,
                    chunk,
                    'twitter_tweets',
                    strict=True,
                    llm=llm,
                )
        except MemoryExtractionError as exc:
            # A provider 5xx on this chunk means the extractor never produced a
            # batch — not "this chunk has no memories". Do not acknowledge the
            # raw posts (they stay pending and the next sync replays this chunk),
            # and keep extracting the remaining chunks so one provider blip does
            # not starve the batches behind it in the same cycle.
            logger.warning(
                'x_connector: chunk skipped provider_5xx uid=%s posts=%d extractor=%s',
                uid,
                len(post_ids),
                exc.extractor,
            )
            record_fallback(
                component='other',
                from_mode='x_memory_extraction',
                to_mode='chunk_deferred',
                reason='provider_5xx',
                outcome='degraded',
            )
            continue
        if result_guard is not None:
            result_guard()
        if extracted:
            source_id = f"{INTEGRATION_KEY}:{hashlib.sha256('|'.join(post_ids).encode('utf-8')).hexdigest()[:24]}"
            memory_dbs: List[MemoryDB] = []
            for m in extracted:
                mdb = MemoryDB.from_memory(
                    m,
                    uid,
                    None,
                    False,
                    source_id=source_id,
                    source_type="integration:x",
                    source_signal="integration",
                    artifact_ref={"kind": "integration_text", "text_source": "twitter_tweets", "post_ids": post_ids},
                    extractor_id="extract_memories_from_text",
                )
                mdb.manually_added = False
                # Tag with the connector key so X-derived memories are identifiable
                # (and cleanly removable on disconnect / re-import).
                mdb.app_id = INTEGRATION_KEY
                memory_dbs.append(mdb)
            MemoryService(db_client=db).create_external_memory_batch(
                uid,
                memory_dbs,
                memory_system=MemorySystem.CANONICAL,
                consumer='x_connector',
                operation='x_memory_extract',
                upsert_vectors=False,
                require_canonical_promotion=True,
            )
            capture_memory_write(
                principal_id=uid,
                source="twitter_x_connector",
                session_id=source_id,
                memories=memory_dbs,
            )
            total += len(memory_dbs)

        # Do not acknowledge this raw source until every write above succeeds.
        # A failed canonical gate therefore remains visible to the next hourly
        # sync instead of being swallowed by raw-post deduplication.
        x_posts_db.mark_memory_extraction_completed(uid, post_ids)
    return total


# ----------------------------------------------------------------------------
# Public post import
# ----------------------------------------------------------------------------


async def sync_x_for_user(
    uid: str, *, handle: Optional[str] = None, background_flex: Optional[PromotionFlexRunRouter] = None
) -> Dict:
    """Import new public posts, store them raw, extract memories. Returns a summary dict.

    ``handle`` is the account the person just confirmed. Without one, the account
    already saved for this user is read again. A confirmed account is saved only once
    its posts arrive, so a mistyped or private name never reads as connected.
    """
    if await run_blocking(db_executor, account_deletion_blocks_user_work, uid):
        return {'success': False, 'skipped': 'account_deletion', 'new_posts': 0, 'memories_created': 0}
    sync_context = IntegrationTelemetryContext(
        integration_name=X, operation='sync_posts', uid=uid, sync_source=SYNC_SOURCE
    )
    emit_sync_attempted(sync_context)

    def failed(error: str) -> Dict:
        return {'success': False, 'error': error, 'new_posts': 0, 'memories_created': 0}

    integ = await run_blocking(db_executor, users_db.get_integration, uid, INTEGRATION_KEY) or {}
    confirmed = handle is not None
    if handle is not None:
        handle = handle.strip().removeprefix('@')
        if not X_HANDLE.fullmatch(handle):
            emit_sync_failed(sync_context, 'invalid_handle')
            return failed('invalid_handle')
    else:
        handle = integ.get('handle') if integ.get('connected') else None
    if not handle:
        emit_sync_failed(sync_context, 'not_connected')
        return failed('not_connected')
    if not social.is_rapid_api_configured():
        # A permanent condition for this deployment, not a fetch error.
        logger.info('x_connector: public posts lookup is not configured, uid=%s', uid)
        emit_sync_failed(sync_context, 'rapidapi_not_configured')
        return failed('rapidapi_not_configured')

    # Mark syncing so clients can show progress while this runs.
    await run_blocking(db_executor, users_db.set_integration, uid, INTEGRATION_KEY, {'syncing': True})
    try:
        timeline = await social.get_twitter_timeline(handle)
    except Exception as e:
        logger.error('x_connector: public posts lookup failed for uid=%s (error_type=%s)', uid, type(e).__name__)
        await run_blocking(db_executor, users_db.set_integration, uid, INTEGRATION_KEY, {'syncing': False})
        emit_sync_failed(sync_context, e)
        return failed('fetch_failed')
    if not timeline.timeline:
        # A private, empty or missing account: nothing came in, so nothing succeeded.
        await run_blocking(db_executor, users_db.set_integration, uid, INTEGRATION_KEY, {'syncing': False})
        emit_sync_failed(sync_context, 'no_public_posts')
        return failed('no_public_posts')
    new_posts = [
        {'id': str(t.id), 'text': t.text, 'created_at': t.created_at, 'kind': x_posts_db.KIND_TWEET}
        for t in timeline.timeline
    ]

    try:
        written = await run_blocking(db_executor, x_posts_db.save_x_posts, uid, new_posts)
        # Raw rows own extraction progress. This includes interrupted prior
        # writes (and legacy rows without a state), so canonical gate failures
        # replay incrementally rather than becoming invisible after raw dedupe.
        pending_posts = await run_blocking(
            db_executor,
            x_posts_db.get_pending_memory_extraction_posts,
            uid,
            MAX_PENDING_MEMORY_EXTRACTION_POSTS,
        )
        # Vector-index the raw posts so agents can semantically search the actual
        # tweets (not just the extracted memories) via the MCP search_x_posts tool.
        # Chunk to stay within Pinecone's per-upsert vector limit (~100).
        items_to_index = [
            {'post_id': p['id'], 'content': p.get('text', ''), 'kind': p.get('kind', 'tweet')} for p in pending_posts
        ]
        for i in range(0, len(items_to_index), 100):
            try:
                await run_blocking(db_executor, upsert_x_post_vectors_batch, uid, items_to_index[i : i + 100])
            except Exception as e:
                logger.warning(
                    'x_connector: failed to index x_posts chunk[%s:%s] for uid=%s (error_type=%s)',
                    i,
                    i + 100,
                    uid,
                    type(e).__name__,
                )
        extraction_llm = (
            background_flex.llm_for_uid(
                uid,
                standard_feature='memories',
                flex_feature='x_memory_extraction_flex',
                workload='x_memory_extraction',
            )
            if background_flex is not None
            else None
        )
        if extraction_llm is None:
            # Flag-off and manual callers retain the exact legacy call.
            memories_created = await run_blocking(db_executor, _extract_and_index, uid, pending_posts)
        else:
            memories_created = await run_blocking(
                db_executor,
                _extract_and_index,
                uid,
                pending_posts,
                llm=extraction_llm,
                result_guard=background_flex.assert_result_current if background_flex else None,
            )
        post_count = await run_blocking(db_executor, x_posts_db.count_x_posts, uid)

        await run_blocking(
            db_executor,
            users_db.set_integration,
            uid,
            INTEGRATION_KEY,
            {
                # Only a confirmation connects: a re-read must not undo a disconnect made meanwhile.
                **({'connected': True, 'handle': handle} if confirmed else {}),
                'last_synced_at': datetime.now(timezone.utc).isoformat(),
                'last_sync_source': SYNC_SOURCE,
                'post_count': post_count,
                'memory_count': int(integ.get('memory_count', 0)) + memories_created,
                'syncing': False,
            },
        )
        if confirmed:
            await run_blocking(db_executor, _register_user, uid)
    except PromotionFlexDeferred:
        try:
            await run_blocking(db_executor, users_db.set_integration, uid, INTEGRATION_KEY, {'syncing': False})
        except Exception as cleanup_error:
            logger.warning(
                'x_connector: failed to clear syncing after Flex deferral for uid=%s (error_type=%s)',
                uid,
                type(cleanup_error).__name__,
            )
        logger.info('x_connector: scheduled Flex extraction deferred uid=%s', uid)
        raise
    except Exception as e:
        try:
            await run_blocking(db_executor, users_db.set_integration, uid, INTEGRATION_KEY, {'syncing': False})
        except Exception as cleanup_error:
            logger.warning(
                'x_connector: failed to clear syncing after sync failure for uid=%s (error_type=%s)',
                uid,
                type(cleanup_error).__name__,
            )
        emit_sync_failed(sync_context, e)
        raise

    emit_sync_succeeded(
        sync_context,
        item_count=written,
        memories_created=memories_created,
    )
    return {
        'success': True,
        'source': SYNC_SOURCE,
        'new_posts': written,
        'memories_created': memories_created,
    }


def connection_status(uid: str) -> Dict:
    integ = users_db.get_integration(uid, INTEGRATION_KEY)
    if not integ or not integ.get('connected'):
        return {'success': True, 'connected': False}
    return {
        'success': True,
        'connected': True,
        'handle': integ.get('handle'),
        'post_count': integ.get('post_count', 0),
        'memory_count': integ.get('memory_count', 0),
        'syncing': bool(integ.get('syncing', False)),
        'last_synced_at': integ.get('last_synced_at'),
        'last_sync_source': integ.get('last_sync_source'),
    }


def disconnect(uid: str) -> None:
    # The token fields date from the retired X sign-in; stopping an import still clears them.
    users_db.set_integration(uid, INTEGRATION_KEY, {'connected': False, 'access_token': '', 'refresh_token': ''})
    _unregister_user(uid)


# ----------------------------------------------------------------------------
# Periodic background sync (hosted by x-connector-sync-job; Scheduler owns cadence)
# ----------------------------------------------------------------------------


async def run_x_sync_job(*, job_started_at: Optional[float] = None) -> Dict:
    """Incrementally sync every connected X user. Errors are isolated per user;
    a slow/failed account never blocks the others.

    The summary always includes ``failed`` and ``errors``. Global listing
    failures populate ``errors`` so the Cloud Run entrypoint can exit non-zero
    instead of looking healthy to Scheduler (#9298 / #11183).
    """
    try:
        uids = [d.id for d in db.collection(_REGISTRY_COLLECTION).stream()]
    except Exception as e:
        logger.error('x_connector: sync job could not list users (error_type=%s)', type(e).__name__)
        return {
            'users': 0,
            'synced': 0,
            'new_posts': 0,
            'failed': 0,
            'errors': [f'list_users: {type(e).__name__}'],
        }

    background_flex = PromotionFlexRunRouter(db_client=db, started_at=job_started_at)
    synced = 0
    failed = 0
    new_posts = 0
    skipped = 0
    for uid in uids:
        try:
            if await run_blocking(db_executor, account_deletion_blocks_user_work, uid):
                skipped += 1
                continue
            result = await sync_x_for_user(uid, background_flex=background_flex)
            if result.get('skipped') == 'account_deletion':
                skipped += 1
                continue
            if result.get('error') in ('not_connected', 'no_public_posts'):
                # The account has nothing to read; that says nothing about the lookup's health.
                skipped += 1
            elif result.get('success'):
                synced += 1
                new_posts += int(result.get('new_posts', 0))
            else:
                failed += 1
        except PromotionFlexDeferred:
            logger.info('x_connector: scheduled Flex extraction deferred uid=%s', uid)
        except Exception as e:
            failed += 1
            logger.warning('x_connector: sync job failed for uid=%s (error_type=%s)', uid, type(e).__name__)
        await asyncio.sleep(_SYNC_JOB_USER_SPACING_SEC)

    logger.info(
        f'x_connector: sync job done — users={len(uids)} synced={synced} skipped={skipped} '
        f'failed={failed} new_posts={new_posts}'
    )
    return {
        'users': len(uids),
        'synced': synced,
        'skipped': skipped,
        'new_posts': new_posts,
        'failed': failed,
        'errors': [],
    }


def raise_if_x_sync_job_failed(summary: Dict) -> None:
    """Fail the Cloud Run Job when the scheduled sync contract could not complete.

    Mirrors the retired memory-maintenance-job exit contract: inspect the
    summary and raise so Scheduler / Cloud Run show a failed execution instead
    of a silent healthy no-op.
    """
    errors = list(summary.get('errors') or [])
    if errors:
        raise RuntimeError(f"x-connector-sync-job failed: {'; '.join(str(e) for e in errors)}")

    users = int(summary.get('users') or 0)
    synced = int(summary.get('synced') or 0)
    failed = int(summary.get('failed') or 0)
    skipped = int(summary.get('skipped') or 0)
    actionable = max(0, users - skipped)
    # Empty registry is a valid healthy run. Total failure across every connected
    # user means the sync contract did not complete even though listing worked.
    if actionable > 0 and synced == 0 and failed >= actionable:
        raise RuntimeError(
            f"x-connector-sync-job failed: synced 0/{actionable} eligible connected user(s) (failed={failed})"
        )
