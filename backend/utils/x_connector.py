"""X (Twitter) connector: OAuth2 + incremental ingest with a RapidAPI fallback.

Design (see also database/x_posts.py):
  * Connect via the official X API using OAuth2 Authorization Code + PKCE. Tokens
    (incl. the offline.access refresh token) are stored server-side per user.
  * Sync pulls the user's recent tweets + bookmarks via X API v2, stores every
    post RAW under users/{uid}/x_posts, then runs Omi's memory extraction +
    Pinecone indexing over the new posts so they integrate with chat/RAG/persona.
  * If there is no usable token (not connected, refresh failed, or the API
    rate-limits / errors), we fall back to the existing RapidAPI handle-based
    timeline fetch for the user's PUBLIC tweets. Same downstream pipeline.

Required env (X developer app — confidential client):
  X_OAUTH_CLIENT_ID, X_OAUTH_CLIENT_SECRET, X_OAUTH_REDIRECT_URI
  (optional) X_OAUTH_SCOPES — defaults to the read scopes + offline.access.
"""

import asyncio
import base64
import hashlib
import logging
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlencode

import httpx
from google.cloud.firestore_v1 import transactional

from database import redis_db
from database import users as users_db
from database import x_posts as x_posts_db
from database.account_deletion_marker import account_deletion_blocks_user_work
from database._client import db, get_firestore_client, run_transactional
from database.conversation_effect_fence import require_account_not_erasing
from database.live_account_writes import set_for_account
from database.vector_db import delete_x_post_vectors, upsert_x_post_vectors_batch
from models.memories import MemoryDB
from models.memory_contracts import MemoryExtractionError
from utils.llm.memories import extract_memories_from_text
from utils.memory.memory_service import MemoryService
from utils.memory.memory_system import MemorySystem
from utils.memory.promotion_flex import PromotionFlexDeferred, PromotionFlexRunRouter
from utils.observability.fallback import record_fallback
from testing.parity_pack_v0.live_capture import capture_memory_write
from utils.executors import db_executor, run_blocking
from utils.log_sanitizer import sanitize
from utils import social
from utils.integration_telemetry import (
    IntegrationTelemetryContext,
    X,
    emit_auth_refresh_attempted,
    emit_auth_refresh_failed,
    emit_auth_refresh_succeeded,
    emit_sync_attempted,
    emit_sync_failed,
    emit_sync_succeeded,
)

logger = logging.getLogger(__name__)

INTEGRATION_KEY = 'x'  # users/{uid}/integrations/x

X_CLIENT_ID = os.getenv('X_OAUTH_CLIENT_ID')
X_CLIENT_SECRET = os.getenv('X_OAUTH_CLIENT_SECRET')
X_REDIRECT_URI = os.getenv('X_OAUTH_REDIRECT_URI')
X_SCOPES = os.getenv('X_OAUTH_SCOPES', 'tweet.read users.read bookmark.read like.read offline.access')

# Use x.com (not twitter.com): after X's domain migration the user's auth
# session cookies live on x.com, so the twitter.com authorize page shows a
# "you have to be logged in to X" loop even for logged-in users.
AUTHORIZE_URL = 'https://x.com/i/oauth2/authorize'
TOKEN_URL = 'https://api.x.com/2/oauth2/token'
API_BASE = 'https://api.x.com/2'

OAUTH_STATE_TTL = 600  # seconds
_STATE_PREFIX = 'x_oauth_state:'

# Lightweight registry of connected users so the periodic sync job can enumerate
# them without a collection-group query/index. Written on connect, removed on
# disconnect.
_REGISTRY_COLLECTION = 'x_connector_users'
_SYNC_JOB_USER_SPACING_SEC = 1.5  # gap between users to stay gentle on X limits
_SYNC_STALE_AFTER = timedelta(hours=1)  # a `syncing` flag older than this is abandoned
_SYNC_LOCK_PREFIX = 'x_sync_lock:'
_SYNC_LOCK_TTL_SECONDS = int(_SYNC_STALE_AFTER.total_seconds())
_SYNC_LOCK_RENEW_INTERVAL_SECONDS = 300.0
_RENEW_SYNC_LOCK_LUA = (
    "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('expire', KEYS[1], ARGV[2]) else return 0 end"
)
_RELEASE_SYNC_LOCK_LUA = (
    "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end"
)

# Cap how much we pull per sync to stay well within X rate limits.
MAX_TWEET_PAGES = 4  # ~4 * 100 = up to 400 recent tweets per sync
MAX_BOOKMARK_PAGES = 2
MEMORY_BATCH_CHARS = 8000  # group post text into ~8k-char chunks for extraction
X_VECTOR_BATCH_SIZE = 100
MAX_PENDING_MEMORY_EXTRACTION_POSTS = 200  # bounded incremental replay of durable raw sources


def is_oauth_configured() -> bool:
    return bool(X_CLIENT_ID and X_CLIENT_SECRET and X_REDIRECT_URI)


# ----------------------------------------------------------------------------
# OAuth2 + PKCE
# ----------------------------------------------------------------------------


def _gen_pkce() -> Tuple[str, str]:
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(64)).rstrip(b'=').decode('ascii')
    digest = hashlib.sha256(verifier.encode('ascii')).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b'=').decode('ascii')
    return verifier, challenge


# The desktop supplies its registered X callback. Windows omits the target.
_ALLOWED_REDIRECT_TARGETS = frozenset(
    {'omi://x/callback', 'omi-computer://x/callback', 'omi-computer-dev://x/callback'}
)


def sanitize_redirect_url(url: Optional[str]) -> Optional[str]:
    """Return the canonical URL for a registered application callback."""
    if not isinstance(url, str):
        return None
    url = url.strip()
    return url if url in _ALLOWED_REDIRECT_TARGETS else None


def build_authorize_url(uid: str, success_redirect_url: Optional[str] = None) -> str:
    """Create the X authorize URL and stash the PKCE verifier + uid in Redis,
    keyed by the opaque `state` we hand to X."""
    if not is_oauth_configured():
        raise RuntimeError('X OAuth is not configured (missing X_OAUTH_CLIENT_ID/SECRET/REDIRECT_URI)')

    redirect = sanitize_redirect_url(success_redirect_url)
    if success_redirect_url is not None and redirect is None:
        raise ValueError('success_redirect_url is not an allowed redirect target')

    verifier, challenge = _gen_pkce()
    state = secrets.token_urlsafe(32)

    redis_db.r.setex(
        f'{_STATE_PREFIX}{state}',
        OAUTH_STATE_TTL,
        f"{uid}\n{verifier}\n{redirect or ''}",
    )

    params = {
        'response_type': 'code',
        'client_id': X_CLIENT_ID,
        'redirect_uri': X_REDIRECT_URI,
        'scope': X_SCOPES,
        'state': state,
        'code_challenge': challenge,
        'code_challenge_method': 'S256',
    }
    return f'{AUTHORIZE_URL}?{urlencode(params)}'


def consume_oauth_state(state: str) -> Optional[Dict[str, str]]:
    raw = redis_db.r.getdel(f'{_STATE_PREFIX}{state}')
    if not raw:
        return None
    if isinstance(raw, bytes):
        raw = raw.decode('utf-8')
    parts = raw.split('\n')
    if len(parts) < 2:
        return None
    # Revalidate states created by older versions during a rolling deployment.
    stored_redirect = sanitize_redirect_url(parts[2]) if len(parts) > 2 else None
    return {
        'uid': parts[0],
        'verifier': parts[1],
        'success_redirect_url': stored_redirect or '',
    }


def _basic_auth_header() -> Dict[str, str]:
    token = base64.b64encode(f'{X_CLIENT_ID}:{X_CLIENT_SECRET}'.encode()).decode()
    return {'Authorization': f'Basic {token}'}


async def exchange_code(code: str, verifier: str) -> Dict:
    logger.info(f'exchange_code: using redirect_uri={X_REDIRECT_URI!r} client_id={X_CLIENT_ID[:8]!r}…')
    data = {
        'grant_type': 'authorization_code',
        'code': code,
        'redirect_uri': X_REDIRECT_URI,
        'code_verifier': verifier,
        'client_id': X_CLIENT_ID,
    }
    async with httpx.AsyncClient(timeout=httpx.Timeout(15.0, connect=3.0)) as client:
        resp = await client.post(TOKEN_URL, data=data, headers=_basic_auth_header())
        if resp.status_code >= 400:
            logger.error(f'exchange_code: X returned {resp.status_code}: {sanitize(resp.text[:500])}')
        resp.raise_for_status()
        return resp.json()


async def _refresh(refresh_token: str) -> Dict:
    data = {
        'grant_type': 'refresh_token',
        'refresh_token': refresh_token,
        'client_id': X_CLIENT_ID,
    }
    async with httpx.AsyncClient(timeout=httpx.Timeout(15.0, connect=3.0)) as client:
        resp = await client.post(TOKEN_URL, data=data, headers=_basic_auth_header())
        resp.raise_for_status()
        return resp.json()


def _token_fields(token_resp: Dict) -> dict:
    expires_in = int(token_resp.get('expires_in', 7200))
    data = {
        'connected': True,
        'access_token': token_resp['access_token'],
        'expires_at': (datetime.now(timezone.utc) + timedelta(seconds=expires_in)).isoformat(),
        'scope': token_resp.get('scope', X_SCOPES),
    }
    if token_resp.get('refresh_token'):
        data['refresh_token'] = token_resp['refresh_token']
    return data


def _store_tokens(
    uid: str,
    token_resp: Dict,
    handle: Optional[str] = None,
    x_user_id: Optional[str] = None,
    *,
    during_grace: bool = False,
):
    data = _token_fields(token_resp)
    if handle:
        data['handle'] = handle
    if x_user_id:
        data['x_user_id'] = x_user_id
    users_db.set_integration(uid, INTEGRATION_KEY, data, during_grace=during_grace)
    _register_user(uid)


def _register_user(uid: str) -> None:
    try:
        fields = {'uid': uid, 'updated_at': datetime.now(timezone.utc)}
        registry_ref = db.collection(_REGISTRY_COLLECTION).document(uid)
        set_for_account(uid, registry_ref, fields, client=db, merge=True, during_grace=True)
    except Exception as e:
        logger.warning('x_connector: failed to register user %s for sync (error_type=%s)', uid, type(e).__name__)


def _unregister_user(uid: str) -> None:
    try:
        db.collection(_REGISTRY_COLLECTION).document(uid).delete()
    except Exception as e:
        logger.warning('x_connector: failed to unregister user %s (error_type=%s)', uid, type(e).__name__)


def _fresh_token(integ: Dict) -> Optional[str]:
    if not integ.get('connected'):
        return None
    try:
        expiry = datetime.fromisoformat(integ['expires_at'])
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        if expiry > datetime.now(timezone.utc) + timedelta(seconds=60):
            return integ.get('access_token')
    except (KeyError, TypeError, ValueError):
        pass
    return None


def _revoke(refresh: str) -> None:
    try:
        response = httpx.post(
            f'{API_BASE}/oauth2/revoke',
            data={'token': refresh, 'token_type_hint': 'refresh_token'},
            headers=_basic_auth_header(),
            timeout=5,
        )
        response.raise_for_status()
    except Exception as exc:
        logger.warning('X token revocation failed (error_type=%s)', type(exc).__name__)


def _persist_refresh(uid: str, generation: int, previous: str, tokens: Dict) -> bool:
    client = get_firestore_client()
    ref = client.collection('users').document(uid).collection('integrations').document(INTEGRATION_KEY)
    fields = _token_fields(tokens)
    fields.pop('connected')
    fields['updated_at'] = datetime.now(timezone.utc)
    registry = client.collection(_REGISTRY_COLLECTION).document(uid)

    @transactional
    def persist(transaction):
        require_account_not_erasing(transaction, client, uid)
        current = ref.get(transaction=transaction).to_dict() or {}
        if not current.get('connected') or current.get('connection_generation', 0) != generation:
            return False
        if current.get('refresh_token') != previous:
            # A timed-out commit may already have stored this rotation.
            return (
                current.get('refresh_token') == fields.get('refresh_token', previous)
                and current.get('access_token') == fields['access_token']
            )
        transaction.update(ref, fields)
        transaction.set(registry, {'uid': uid, 'updated_at': fields['updated_at']}, merge=True)
        return True

    return run_transactional(client, persist, attempts=3, transient=True)


async def get_valid_access_token(uid: str) -> Optional[str]:
    async def read():
        return await run_blocking(db_executor, users_db.get_integration, uid, INTEGRATION_KEY) or {}

    integ = await read()
    fresh = _fresh_token(integ)
    if fresh or not integ.get('connected') or not integ.get('refresh_token'):
        return fresh

    key = f'x_connector:refresh_lock:{uid}'
    owner = secrets.token_hex(16)
    deadline = asyncio.get_running_loop().time() + 5
    try:
        async with asyncio.timeout_at(deadline):
            while not await run_blocking(db_executor, redis_db.r.set, key, owner, nx=True, ex=30):
                await asyncio.sleep(0.1)
    except Exception as exc:
        logger.warning('X refresh lock unavailable (error_type=%s)', type(exc).__name__)
        return _fresh_token(await read())

    try:
        integ = await read()
        fresh = _fresh_token(integ)
        refresh = integ.get('refresh_token')
        if fresh or not integ.get('connected') or not refresh:
            return fresh
        generation = integ.get('connection_generation', 0)
        context = IntegrationTelemetryContext(integration_name=X, operation='refresh_token', uid=uid)
        emit_auth_refresh_attempted(context)
        try:
            tokens = await _refresh(refresh)
            if not await run_blocking(db_executor, _persist_refresh, uid, generation, refresh, tokens):
                if tokens.get('refresh_token'):
                    await run_blocking(db_executor, _revoke, tokens['refresh_token'])
                emit_auth_refresh_failed(context, 'connection_changed')
                return None
            emit_auth_refresh_succeeded(context)
            return tokens['access_token']
        except Exception as exc:
            logger.warning('X token refresh failed (error_type=%s)', type(exc).__name__)
            emit_auth_refresh_failed(context, exc)
            return None
    finally:
        try:
            await run_blocking(
                db_executor,
                redis_db.r.eval,
                "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) end return 0",
                1,
                key,
                owner,
            )
        except Exception as exc:
            logger.warning('X refresh unlock failed (error_type=%s)', type(exc).__name__)


# ----------------------------------------------------------------------------
# X API v2 fetch
# ----------------------------------------------------------------------------


async def _api_get(token: str, path: str, params: Dict) -> Dict:
    async with httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=3.0)) as client:
        resp = await client.get(f'{API_BASE}{path}', params=params, headers={'Authorization': f'Bearer {token}'})
        resp.raise_for_status()
        return resp.json()


async def fetch_me(token: str) -> Dict:
    data = await _api_get(token, '/users/me', {})
    return data.get('data', {})


def _tweet_to_post(t: Dict, kind: str) -> Dict:
    return {
        'id': str(t.get('id')),
        'text': t.get('text', ''),
        'created_at': t.get('created_at', ''),
        'kind': kind,
        'lang': t.get('lang'),
        'metrics': t.get('public_metrics'),
    }


async def _fetch_paged(
    token: str, path: str, kind: str, max_pages: int, extra: Dict, pagination_token: Optional[str] = None
) -> Tuple[List[Dict], Optional[str]]:
    posts: List[Dict] = []
    params = {
        'max_results': 100,
        'tweet.fields': 'created_at,lang,public_metrics',
    }
    params.update(extra)
    for _ in range(max_pages):
        if pagination_token:
            params['pagination_token'] = pagination_token
        data = await _api_get(token, path, params)
        for t in data.get('data', []) or []:
            posts.append(_tweet_to_post(t, kind))
        pagination_token = data.get('meta', {}).get('next_token')
        if not pagination_token:
            break
    return posts, pagination_token


async def fetch_tweets(
    token: str, x_user_id: str, since_id: Optional[str], cursor: Optional[str] = None
) -> Tuple[List[Dict], Optional[str]]:
    extra = {'exclude': 'retweets'}
    if since_id:
        extra['since_id'] = since_id
    return await _fetch_paged(
        token, f'/users/{x_user_id}/tweets', x_posts_db.KIND_TWEET, MAX_TWEET_PAGES, extra, cursor
    )


async def fetch_bookmarks(token: str, x_user_id: str, cursor: Optional[str] = None) -> Tuple[List[Dict], Optional[str]]:
    try:
        return await _fetch_paged(
            token, f'/users/{x_user_id}/bookmarks', x_posts_db.KIND_BOOKMARK, MAX_BOOKMARK_PAGES, {}, cursor
        )
    except Exception as e:
        logger.info('x_connector: bookmarks fetch skipped/failed (error_type=%s)', type(e).__name__)
        return [], cursor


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
            extracted = extract_memories_from_text(uid, chunk, 'twitter_tweets', strict=True, llm=llm)
        except MemoryExtractionError as exc:
            x_posts_db.record_memory_extraction_failure(uid, post_ids)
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
# Sync orchestrator (official API first, RapidAPI fallback)
# ----------------------------------------------------------------------------


def _save_sync_state(uid: str, fields: Dict[str, Any]) -> None:
    """Kept while the owner can still cancel a deletion, so a running sync closes its own bookkeeping."""
    users_db.set_integration(uid, INTEGRATION_KEY, fields, during_grace=True)


def _x_connection_active(uid: str, expected_gen: int) -> bool:
    """True while X has not been disconnected or rotated past ``expected_gen``."""
    current = users_db.get_integration(uid, INTEGRATION_KEY) or {}
    if current.get('connected') is False:
        return False
    return int(current.get('connection_generation') or 0) == expected_gen


def _acquire_sync_lock(uid: str) -> Optional[str]:
    """Atomically claim a per-user sync lease in Redis; fail closed if unavailable."""
    token = secrets.token_hex(16)
    try:
        acquired = redis_db.r.set(
            f'{_SYNC_LOCK_PREFIX}{uid}',
            token,
            nx=True,
            ex=_SYNC_LOCK_TTL_SECONDS,
        )
        return token if acquired else None
    except Exception as exc:
        logger.warning(
            'x_connector: sync lock redis unavailable for uid=%s (error_type=%s)',
            uid,
            type(exc).__name__,
        )
        return None


def _renew_sync_lock(uid: str, token: str) -> bool:
    try:
        return bool(
            redis_db.r.eval(_RENEW_SYNC_LOCK_LUA, 1, f'{_SYNC_LOCK_PREFIX}{uid}', token, _SYNC_LOCK_TTL_SECONDS)
        )
    except Exception as exc:
        logger.warning(
            'x_connector: failed to renew sync lock for uid=%s (error_type=%s)',
            uid,
            type(exc).__name__,
        )
        return False


async def _keep_sync_lock_alive(uid: str, token: str) -> None:
    """Keep the Redis lease and Firestore sync_started_at fresh while this sync runs."""
    while True:
        await asyncio.sleep(_SYNC_LOCK_RENEW_INTERVAL_SECONDS)
        renewed = await run_blocking(db_executor, _renew_sync_lock, uid, token)
        if not renewed:
            return
        try:
            await run_blocking(db_executor, _save_sync_state, uid, {'sync_started_at': datetime.now(timezone.utc)})
        except Exception as exc:
            logger.warning(
                'x_connector: failed to refresh sync_started_at for uid=%s (error_type=%s)',
                uid,
                type(exc).__name__,
            )


def _release_sync_lock(uid: str, token: str) -> None:
    if not token:
        return
    try:
        redis_db.r.eval(_RELEASE_SYNC_LOCK_LUA, 1, f'{_SYNC_LOCK_PREFIX}{uid}', token)
    except Exception as exc:
        logger.warning(
            'x_connector: failed to release sync lock for uid=%s (error_type=%s)',
            uid,
            type(exc).__name__,
        )


async def sync_x_for_user(uid: str, *, background_flex: Optional[PromotionFlexRunRouter] = None) -> Dict:
    """Pull new X posts, store raw, extract memories. Returns a summary dict."""
    if await run_blocking(db_executor, account_deletion_blocks_user_work, uid):
        return {'success': False, 'skipped': 'account_deletion', 'new_posts': 0, 'memories_created': 0}
    sync_context = IntegrationTelemetryContext(integration_name=X, operation='sync_posts', uid=uid)
    emit_sync_attempted(sync_context)
    lock_token = await run_blocking(db_executor, _acquire_sync_lock, uid)
    if lock_token is None:
        return {'success': False, 'skipped': 'in_progress', 'new_posts': 0, 'memories_created': 0}
    renew_task = asyncio.create_task(_keep_sync_lock_alive(uid, lock_token))
    try:
        integ = await run_blocking(db_executor, users_db.get_integration, uid, INTEGRATION_KEY) or {}
        if integ.get('connected') is False:
            return {'success': False, 'skipped': 'disconnected', 'new_posts': 0, 'memories_created': 0}
        start_gen = int(integ.get('connection_generation') or 0)
        # A process that dies mid-sync leaves the flag set; measure staleness from
        # sync_started_at (not updated_at, which token/disconnect writes refresh).
        sync_started_at = integ.get('sync_started_at') or integ.get('updated_at')
        if integ.get('syncing') and not (
            sync_started_at and datetime.now(timezone.utc) - sync_started_at > _SYNC_STALE_AFTER
        ):
            return {'success': False, 'skipped': 'in_progress', 'new_posts': 0, 'memories_created': 0}
        # Mark syncing so the desktop can show live progress while this runs in the
        # background (the OAuth callback kicks this off as a background task).
        await run_blocking(
            db_executor,
            _save_sync_state,
            uid,
            {'syncing': True, 'sync_started_at': datetime.now(timezone.utc)},
        )
        since_id = integ.get('tweet_since_id')
        if not integ.get('tweet_next_token') and not integ.get('tweet_walk_started'):
            since_id = await run_blocking(db_executor, x_posts_db.get_newest_tweet_id, uid)
        cursors = {}

        new_posts: List[Dict] = []
        source = None
        token = await get_valid_access_token(uid)

        if token:
            try:
                x_user_id = integ.get('x_user_id')
                handle = integ.get('handle')
                if not x_user_id:
                    me = await fetch_me(token)
                    x_user_id = str(me.get('id')) if me.get('id') else None
                    handle = me.get('username') or handle
                    if x_user_id:
                        await run_blocking(
                            db_executor,
                            _save_sync_state,
                            uid,
                            {'x_user_id': x_user_id, 'handle': handle},
                        )
                if x_user_id:
                    tweets, tweet_next = await fetch_tweets(token, x_user_id, since_id, integ.get('tweet_next_token'))
                    bookmarks, bookmark_next = await fetch_bookmarks(token, x_user_id, integ.get('bookmark_next_token'))
                    cursors = {
                        'tweet_walk_started': False,
                        'tweet_since_id': since_id if tweet_next else None,
                        'tweet_next_token': tweet_next,
                        'bookmark_next_token': bookmark_next,
                    }
                    new_posts = tweets + bookmarks
                    source = 'oauth'
            except Exception as e:
                logger.warning(
                    'x_connector: official API sync failed for uid=%s, falling back (error_type=%s)',
                    uid,
                    type(e).__name__,
                )
                emit_sync_failed(
                    IntegrationTelemetryContext(
                        integration_name=X,
                        operation='fetch_oauth_posts',
                        uid=uid,
                        sync_source='oauth',
                    ),
                    e,
                )

        # Fallback: RapidAPI public timeline by handle.
        if source is None:
            handle = integ.get('handle')
            if not handle:
                await run_blocking(db_executor, _save_sync_state, uid, {'syncing': False})
                emit_sync_failed(sync_context, 'not_connected')
                return {'success': False, 'error': 'not_connected', 'new_posts': 0, 'memories_created': 0}
            if not social.is_rapid_api_configured():
                # Unset RapidAPI credentials are a permanent condition for this
                # deployment, not a fetch error: skip the fallback instead of
                # burning retries per user on a guaranteed failure.
                await run_blocking(db_executor, _save_sync_state, uid, {'syncing': False})
                logger.info('x_connector: RapidAPI fallback skipped for uid=%s: credentials are not configured', uid)
                emit_sync_failed(sync_context, 'rapidapi_not_configured')
                return {'success': False, 'error': 'rapidapi_not_configured', 'new_posts': 0, 'memories_created': 0}
            try:
                timeline = await social.get_twitter_timeline(handle)
                new_posts = [
                    {
                        'id': str(t.id),
                        'text': t.text,
                        'created_at': t.created_at,
                        'kind': x_posts_db.KIND_TWEET,
                        'sync_source': 'rapidapi',
                    }
                    for t in timeline.timeline
                ]
                source = 'rapidapi'
            except Exception as e:
                logger.error('x_connector: RapidAPI fallback failed for uid=%s (error_type=%s)', uid, type(e).__name__)
                await run_blocking(db_executor, _save_sync_state, uid, {'syncing': False})
                emit_sync_failed(
                    IntegrationTelemetryContext(
                        integration_name=X,
                        operation='fetch_tweets',
                        uid=uid,
                        sync_source='rapidapi',
                    ),
                    e,
                )
                emit_sync_failed(sync_context, e)
                return {'success': False, 'error': 'fetch_failed', 'new_posts': 0, 'memories_created': 0}

        try:
            current = await run_blocking(db_executor, users_db.get_integration, uid, INTEGRATION_KEY) or {}
            if not current.get('connected') or current.get('connection_generation', 0) != integ.get(
                'connection_generation', 0
            ):
                emit_sync_failed(sync_context, 'connection_changed')
                return {'success': False, 'error': 'not_connected', 'new_posts': 0, 'memories_created': 0}
            if cursors.get('tweet_next_token') and not integ.get('tweet_next_token'):
                # If the worker dies between raw storage and checkpointing, replay
                # the first page with the original lower bound (which may be null).
                await run_blocking(
                    db_executor, _save_sync_state, uid, {'tweet_walk_started': True, 'tweet_since_id': since_id}
                )
            written = await run_blocking(db_executor, x_posts_db.save_x_posts, uid, new_posts)
            current = await run_blocking(db_executor, users_db.get_integration, uid, INTEGRATION_KEY) or {}
            if not current.get('connected') or current.get('connection_generation', 0) != integ.get(
                'connection_generation', 0
            ):
                emit_sync_failed(sync_context, 'connection_changed')
                return {'success': False, 'error': 'not_connected', 'new_posts': 0, 'memories_created': 0}
            if cursors:
                await run_blocking(db_executor, _save_sync_state, uid, cursors)
            # Raw rows own extraction progress. This includes interrupted prior
            # writes and re-fetched legacy rows, so canonical gate failures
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
            # Re-check connection_generation before and after upserts so a concurrent
            # disconnect (which increments connection_generation BEFORE purging ns_x)
            # cannot be raced by stale sync writes.
            items_to_index = [
                {'post_id': p['id'], 'content': p.get('text', ''), 'kind': p.get('kind', 'tweet')}
                for p in pending_posts
            ]
            disconnected_mid_sync = False
            indexed_any = False
            failed_post_ids: set[str] = set()
            first_vector_error: Optional[Exception] = None
            for i in range(0, len(items_to_index), X_VECTOR_BATCH_SIZE):
                if not await run_blocking(db_executor, _x_connection_active, uid, start_gen):
                    disconnected_mid_sync = True
                    break
                chunk = items_to_index[i : i + X_VECTOR_BATCH_SIZE]
                indexed_any = True
                try:
                    await run_blocking(db_executor, upsert_x_post_vectors_batch, uid, chunk)
                except Exception as e:
                    if first_vector_error is None:
                        first_vector_error = e
                    failed_post_ids.update(item['post_id'] for item in chunk)
                    logger.warning(
                        'x_connector: failed to index x_posts chunk[%s:%s] for uid=%s (error_type=%s)',
                        i,
                        i + len(chunk),
                        uid,
                        type(e).__name__,
                    )
            if not disconnected_mid_sync and indexed_any:
                if not await run_blocking(db_executor, _x_connection_active, uid, start_gen):
                    disconnected_mid_sync = True
            if disconnected_mid_sync:
                if indexed_any:
                    try:
                        await run_blocking(db_executor, delete_x_post_vectors, uid)
                        await run_blocking(db_executor, _save_sync_state, uid, {'ns_x_cleanup_pending': False})
                    except Exception as cleanup_error:
                        logger.error(
                            'x_connector: post-race ns_x cleanup failed uid=%s (error_type=%s); stays pending',
                            uid,
                            type(cleanup_error).__name__,
                        )
                await run_blocking(db_executor, _save_sync_state, uid, {'syncing': False})
                return {'success': False, 'skipped': 'disconnected', 'new_posts': written, 'memories_created': 0}
            extractable_posts = [p for p in pending_posts if p['id'] not in failed_post_ids]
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
            if failed_post_ids and not extractable_posts:
                memories_created = 0
            elif extraction_llm is None:
                # Flag-off and manual/OAuth callers retain the exact legacy call.
                memories_created = await run_blocking(db_executor, _extract_and_index, uid, extractable_posts)
            else:
                memories_created = await run_blocking(
                    db_executor,
                    _extract_and_index,
                    uid,
                    extractable_posts,
                    llm=extraction_llm,
                    result_guard=background_flex.assert_result_current if background_flex else None,
                )
            if first_vector_error is not None:
                raise RuntimeError(
                    f'x_connector: vector upsert failed for {len(failed_post_ids)} post(s)'
                ) from first_vector_error
            post_count = await run_blocking(db_executor, x_posts_db.count_x_posts, uid)

            await run_blocking(
                db_executor,
                _save_sync_state,
                uid,
                {
                    'last_synced_at': datetime.now(timezone.utc).isoformat(),
                    'last_sync_source': source,
                    'post_count': post_count,
                    'memory_count': int(integ.get('memory_count', 0)) + memories_created,
                    'syncing': False,
                },
            )
        except PromotionFlexDeferred:
            try:
                await run_blocking(db_executor, _save_sync_state, uid, {'syncing': False})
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
                await run_blocking(db_executor, _save_sync_state, uid, {'syncing': False})
            except Exception as cleanup_error:
                logger.warning(
                    'x_connector: failed to clear syncing after sync failure for uid=%s (error_type=%s)',
                    uid,
                    type(cleanup_error).__name__,
                )
            emit_sync_failed(
                IntegrationTelemetryContext(integration_name=X, operation='sync_posts', uid=uid, sync_source=source),
                e,
            )
            raise

        emit_sync_succeeded(
            IntegrationTelemetryContext(integration_name=X, operation='sync_posts', uid=uid, sync_source=source),
            item_count=written,
            memories_created=memories_created,
        )
        return {
            'success': True,
            'source': source,
            'new_posts': written,
            'memories_created': memories_created,
        }
    finally:
        renew_task.cancel()
        try:
            await renew_task
        except asyncio.CancelledError:
            pass
        await run_blocking(db_executor, _release_sync_lock, uid, lock_token)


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
    """Stop X ingestion immediately, fence in-flight syncs, then purge ns_x vectors."""
    client = get_firestore_client()
    ref = client.collection('users').document(uid).collection('integrations').document(INTEGRATION_KEY)

    @transactional
    def clear(transaction):
        require_account_not_erasing(transaction, client, uid)
        current = ref.get(transaction=transaction).to_dict() or {}
        refresh = current.get('refresh_token') or ''
        transaction.set(
            ref,
            {
                'connected': False,
                'access_token': '',
                'refresh_token': '',
                'syncing': False,
                'connection_generation': int(current.get('connection_generation') or 0) + 1,
                'ns_x_cleanup_pending': True,
                'tweet_walk_started': False,
                'tweet_since_id': None,
                'tweet_next_token': None,
                'bookmark_next_token': None,
                'updated_at': datetime.now(timezone.utc),
            },
            merge=True,
        )
        return refresh

    refresh = run_transactional(client, clear, transient=True)
    if refresh:
        _revoke(refresh)
    _unregister_user(uid)
    try:
        delete_x_post_vectors(uid)
    except Exception as e:
        logger.error(
            'x_connector: ns_x vector cleanup failed after disconnect uid=%s (error_type=%s); marked pending',
            uid,
            type(e).__name__,
        )
        return
    users_db.set_integration(uid, INTEGRATION_KEY, {'ns_x_cleanup_pending': False})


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
            if result.get('skipped'):
                skipped += 1
                continue
            if result.get('success'):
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
