"""Authorized external list caching, normalized queries, and bounded read seams."""

import asyncio
import hashlib
import json
import logging
import os
import time
from concurrent.futures import Future
from dataclasses import dataclass
from datetime import datetime, timezone
from threading import BoundedSemaphore, Lock
from typing import Any, Callable

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import Request, Response
from fastapi.routing import APIRoute
from pydantic import ValidationError
from starlette.exceptions import HTTPException

from database import redis_db, action_item_versions
from database._client import db as firestore_db
from database.released_memory_projection import memory_cache_version
from database.conversation_markers import ConversationMarkersUnavailable, MarkerReadUnavailable, has_markers
from utils import external_polling_cache as polling_cache
from utils.encryption import derive_key
from utils.executors import db_executor, submit_with_context
from utils.mcp_server.cursors import decode_cursor
from utils.mcp_server.errors import ToolExecutionError
from utils.observability.conversation_list_failures import record_developer_list_failure, record_mcp_list_failure
from utils.observability.external_lists import EXTERNAL_LIST_CACHE_TOTAL, observe_action_items_rows
from utils.other.list_budget import ListReadBudget, ListReadBudgetExhausted, list_read_budget_for_request
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)
TTL_SECONDS = 10
VERSIONED_TTL_SECONDS = 900
MAX_BODY_BYTES = 256 * 1024
MAX_ENTRY_BYTES = MAX_BODY_BYTES + 8192
MAX_CACHE_POPULATIONS = 32
MAX_CACHE_WAITERS = 8
_population_slots = BoundedSemaphore(MAX_CACHE_POPULATIONS)
_waiter_slots = BoundedSemaphore(MAX_CACHE_WAITERS)
_client: Any = None
_flights: dict[str, tuple[float, Future]] = {}
_flight_lock = Lock()
_HEADERS = frozenset(
    {
        'x-omi-list-cache',
        'x-omi-effective-limit',
        'x-omi-has-more',
        'x-omi-next-offset',
        'x-omi-next-cursor',
        'x-next-cursor',
        'x-pagination-guidance',
    }
)


def lever_enabled(name: str) -> bool:
    """Each lever ships on; only the literal value false disables it."""
    return os.getenv(name, '').strip().lower() != 'false'


def _redis() -> Any:
    global _client
    if _client is None:
        _client = redis_db.create_bounded_redis_client(0.2)
    return _client


def _fail_open(mode: str) -> None:
    # Never log exceptions, keys, query values, or plaintext/ciphertext.
    record_fallback(
        component='redis_cache', from_mode=mode, to_mode='none', reason='other', outcome='recovered', log=logger
    )


@dataclass
class _Entry:
    uid: str
    key: str
    route: str
    expires_at: float
    started: float
    ttl: int = TTL_SECONDS
    version: str | None = None
    flight: Future | None = None
    # What the response leaves out but a reuse must check again. Never sent to the caller.
    sources: dict[str, Any] | None = None

    def event(self, outcome: str) -> None:
        EXTERNAL_LIST_CACHE_TOTAL.labels(route=self.route, outcome=outcome).inc()

    def eligible(self, response: Response) -> bool:
        reason = None
        if response.status_code != 200:
            reason = 'skip_status'
        elif any(
            response.headers.get(header, '').lower() == 'true'
            for header in ('x-omi-list-truncated', 'x-scan-truncated')
        ):
            reason = 'skip_truncated'
        elif len(response.body) > MAX_BODY_BYTES:
            reason = 'skip_body_size'
        elif time.monotonic() - self.started >= self.ttl or time.time() >= self.expires_at:
            reason = 'skip_expired'
        elif not lever_enabled('OMI_EXTERNAL_LIST_CACHE_ENABLED'):
            reason = 'skip_disabled'
        if reason:
            self.event(reason)
        return reason is None

    def store(self, response: Response) -> None:
        # Recheck after queue delay; the deadline still belongs to query start.
        if not self.eligible(response):
            return
        if self.version is not None and action_item_versions.version(self.uid) != self.version:
            self.event('skip_version_changed')
            return
        body = bytes(response.body)
        try:
            envelope = json.dumps(
                {
                    'expires_at': self.expires_at,
                    'body': body.decode('utf-8'),
                    'sources': self.sources,
                    'headers': {k: v for k, v in response.headers.items() if k.lower() in _HEADERS},
                },
                separators=(',', ':'),
            ).encode('utf-8')
            nonce = os.urandom(12)
            ciphertext = nonce + AESGCM(derive_key(self.uid)).encrypt(nonce, envelope, self.key.encode())
            if len(ciphertext) > MAX_ENTRY_BYTES or time.monotonic() - self.started >= self.ttl:
                return
            # Deduct query/serialization time using the existing Redis SET PX
            # surface. The encrypted absolute deadline also rejects late gets
            # if socket delay makes Redis retain the bytes slightly longer.
            remaining_ms = int(1000 * min(self.expires_at - time.time(), self.ttl - (time.monotonic() - self.started)))
            if remaining_ms <= 0:
                return
            _redis().set(self.key, ciphertext, px=remaining_ms)
            EXTERNAL_LIST_CACHE_TOTAL.labels(route=self.route, outcome='stored').inc()
        except Exception:
            _fail_open('cache_write')

    def join(self, request: Request, response: Response | None, *, memory_version=None, budget=None) -> Response | None:
        """Batch simultaneous identical misses after every caller's auth gates.

        Only sync route workers wait. A busy/unavailable leader falls back to
        each request's original read within one second, without queueing more
        populations or extending the original cache freshness interval.
        """
        if not lever_enabled('OMI_EXTERNAL_LIST_SINGLE_FLIGHT_ENABLED'):
            return None
        try:
            asyncio.get_running_loop()
            return None
        except RuntimeError:
            pass
        now = time.monotonic()
        with _flight_lock:
            for key, (deadline, pending) in list(_flights.items()):
                if deadline <= now:
                    del _flights[key]
                    if not pending.done():
                        pending.set_result(None)
            existing = _flights.get(self.key)
            if existing is None:
                if len(_flights) < MAX_CACHE_POPULATIONS:
                    self.flight = Future()
                    _flights[self.key] = (self.started + min(self.ttl, TTL_SECONDS), self.flight)
                return None
            pending = existing[1]
        slots = _waiter_slots
        if not slots.acquire(blocking=False):
            self.event('coalesce_saturated')
            return None
        try:
            result = pending.result(timeout=min(1.0, max(0.0, existing[0] - now)))
        except TimeoutError:
            self.event('coalesce_timeout')
            return None
        finally:
            slots.release()
        if result is None:
            return None
        body, headers, expires_at, sources = result
        if (
            time.time() >= expires_at
            or not lever_enabled('OMI_EXTERNAL_LIST_CACHE_ENABLED')
            or not lever_enabled('OMI_EXTERNAL_LIST_SINGLE_FLIGHT_ENABLED')
            or (memory_version is not None and memory_cache_version(firestore_db, self.uid, budget) != memory_version)
            or (self.version is not None and action_item_versions.version(self.uid) != self.version)
        ):
            return None
        request.state.external_list_cache_entry = None
        request.state.external_list_sources = sources
        self.event('coalesced')
        return Response(
            content=body, media_type='application/json', headers={**headers, **(response.headers if response else {})}
        )

    def complete(self, response: Response | None) -> None:
        if self.flight is None:
            return
        result = None
        # The sync follower rechecks its captured writer version before use.
        # Completion runs on the event loop and must never perform Redis I/O.
        if response is not None and self.eligible(response):
            result = (
                bytes(response.body),
                {k: v for k, v in response.headers.items() if k.lower() in _HEADERS},
                self.expires_at,
                self.sources,
            )
        with _flight_lock:
            if not self.flight.done():
                self.flight.set_result(result)
            if _flights.get(self.key, (None, None))[1] is self.flight:
                del _flights[self.key]


def cached_list_response(
    request: Request | None,
    response: Response | None,
    *,
    uid: str,
    context: Any,
    query: dict[str, Any],
    max_documents: int | None = None,
    budget: ListReadBudget | None = None,
) -> Response | None:
    """Call AFTER all auth/grant/rate/validation gates, with parsed effective query.

    The route adapter stores the final response-model bytes. Authorization tokens
    are hashed only in-memory as extra isolation for legacy keys lacking IDs.
    No token, uid, app/key ID, or query text is stored in Redis key names.
    """
    if request is None or not lever_enabled('OMI_EXTERNAL_LIST_CACHE_ENABLED'):
        return None
    route = request.url.path
    version = None
    ttl = TTL_SECONDS
    memory_version = None
    if route in {'/v1/dev/user/memories', '/v1/mcp/memories'}:
        memory_version = memory_cache_version(firestore_db, uid, budget)
        if memory_version is None:
            EXTERNAL_LIST_CACHE_TOTAL.labels(route=route, outcome='version_bypass').inc()
            return None
    if route == '/v1/dev/user/action-items' and lever_enabled('OMI_DEV_ACTION_ITEMS_VERSION_CACHE_ENABLED'):
        version = action_item_versions.version(uid)
        if version is None:
            EXTERNAL_LIST_CACHE_TOTAL.labels(route=route, outcome='version_bypass').inc()
            return None  # Busy or unavailable: origin only, never a short-cache fallback.
        ttl = VERSIONED_TTL_SECONDS
    elif response is not None and route in {'/v1/dev/user/conversations', '/v1/dev/user/memories'}:
        ttl = polling_cache.adaptive_ttl(_redis(), request, uid, context, query)
        if ttl > TTL_SECONDS:
            response.headers['X-Omi-List-Cache'] = f'fast-poller; max-age={ttl}'
    identity = {
        'collection_version': version,
        'uid': uid,
        'app': getattr(context, 'app_id', None),
        'key': getattr(context, 'key_id', None),
        'credential': hashlib.sha256(request.headers.get('authorization', '').encode()).hexdigest(),
        'route': route,
        'query': query,
        'max_documents': max_documents,
        'mcp_budget': lever_enabled('OMI_MCP_MEMORY_LIST_BUDGET_ENABLED'),
        'conversation_budget': lever_enabled('OMI_DEV_CONVERSATION_LIST_BUDGET_ENABLED'),
    }
    if memory_version is not None:
        # A delayed fill can only populate the version it started under.
        identity['memory_version'] = memory_version
    if ttl > TTL_SECONDS and version is None:
        identity['poll_ttl'] = ttl  # Normal callers cannot reach extended entries.
    key = (
        'external-list:v2:'
        + hashlib.sha256(json.dumps(identity, sort_keys=True, separators=(',', ':'), default=str).encode()).hexdigest()
    )
    entry = _Entry(uid, key, route, time.time() + ttl, time.monotonic(), ttl, version)
    request.state.external_list_cache_entry = entry
    try:
        raw = _redis().get(key)
        if raw and len(raw) <= MAX_ENTRY_BYTES:
            payload = json.loads(AESGCM(derive_key(uid)).decrypt(raw[:12], raw[12:], key.encode()))
            # An entry from before sources were kept is a miss.
            if (
                'sources' in payload
                and time.time() < payload['expires_at'] <= time.time() + ttl
                and (version is None or action_item_versions.version(uid) == version)
            ):
                headers = {k: v for k, v in payload['headers'].items() if k.lower() in _HEADERS}
                if response is not None:
                    headers.update(response.headers)
                EXTERNAL_LIST_CACHE_TOTAL.labels(route=route, outcome='hit').inc()
                request.state.external_list_cache_entry = None
                request.state.external_list_sources = payload['sources']
                return Response(content=payload['body'].encode(), media_type='application/json', headers=headers)
    except Exception:
        _fail_open('cache_read')
    EXTERNAL_LIST_CACHE_TOTAL.labels(route=route, outcome='miss').inc()
    return entry.join(request, response, memory_version=memory_version, budget=budget)


def _queue_population(entry: _Entry, response: Response) -> None:
    # Never let optional population queue unbounded response bodies on the
    # shared db pool: 32 running/queued bodies retain at most 8 MiB per process.
    if not entry.eligible(response):
        return
    slots = _population_slots
    if not slots.acquire(blocking=False):
        _fail_open('cache_write_saturated')
        return
    try:
        future = submit_with_context(db_executor, entry.store, response)
    except Exception:
        slots.release()
        _fail_open('cache_write_submit')
        return

    def completed(done: Future) -> None:
        slots.release()
        if not done.cancelled() and done.exception() is not None:
            _fail_open('cache_write')

    future.add_done_callback(completed)


def _list_failure_reason(error: BaseException | None) -> str:
    # Tool and HTTP wrappers preserve the original cause. A marker lookup may have failed on a budget charge.
    reason = 'other'
    for _ in range(8):
        if error is None:
            break
        if isinstance(error, ListReadBudgetExhausted):
            return 'budget'
        if isinstance(error, MarkerReadUnavailable):
            reason = 'marker_read'
        error = error.__cause__
    return reason


class ExternalListCacheRoute(APIRoute):
    """Capture bytes only after FastAPI has applied response-model validation."""

    def get_route_handler(self):
        original = super().get_route_handler()

        async def handler(request: Request):
            response = None
            try:
                response = await original(request)
                return response
            except HTTPException as exc:
                if exc.status_code == 503:
                    request.state.list_failure_reason = _list_failure_reason(exc)
                    if self.path == '/v1/dev/user/conversations' and request.method == 'GET':
                        record_developer_list_failure(request, exc)
                    elif self.path == '/v1/mcp/conversations' and request.method == 'GET':
                        record_mcp_list_failure(request, exc)
                raise
            finally:
                entry = getattr(request.state, 'external_list_cache_entry', None)
                if entry is not None:
                    entry.complete(response)
                    if response is not None:
                        _queue_population(entry, response)

        return handler


# Only parsed, effective parameters from the handler are admitted to cache keys.
# New list filters must be added here alongside their route and isolation tests.
_QUERY_FIELDS = {
    '/v1/dev/user/conversations': (
        'limit',
        'offset',
        'start_date',
        'end_date',
        'categories',
        'include_transcript',
        'folder_id',
        'starred',
        'cursor',
    ),
    '/v1/dev/user/memories': ('limit', 'offset', 'categories'),
    '/v1/dev/user/action-items': ('conversation_id', 'completed', 'start_date', 'end_date', 'limit', 'offset'),
    '/v1/mcp/memories': (
        'limit',
        'offset',
        'categories',
        'sort',
        'reviewed',
        'manually_added',
        'updated_after',
        'include_activity',
        'include_sensitive',
        'cursor',
    ),
}


def cached_external_list(
    request: Request | None, response: Response | None, context: Any, parameters: dict[str, Any]
) -> Response | None:
    """Select a fixed allowlist from handler locals; never serialize arbitrary locals."""
    if request is None or not lever_enabled('OMI_EXTERNAL_LIST_CACHE_ENABLED'):
        return None
    fields = _QUERY_FIELDS.get(request.url.path)
    if fields is None:
        return None
    query = {key: parameters[key] for key in fields}
    if request.url.path == '/v1/dev/user/action-items' and lever_enabled(
        'OMI_DEV_ACTION_ITEMS_CACHE_NORMALIZE_ENABLED'
    ):
        for key in ('start_date', 'end_date'):
            value = query[key]
            if isinstance(value, datetime):
                # Firestore treats naive datetimes as UTC. Only the key changes.
                query[key] = value.replace(tzinfo=value.tzinfo or timezone.utc).astimezone(timezone.utc)
    if 'categories' in query:
        query['categories'] = sorted(category.value for category in parameters['category_list'])
    if 'parsed_updated_after' in parameters:
        query['updated_after'] = parameters['parsed_updated_after']
    if request.url.path == '/v1/mcp/memories' and query['cursor'] is not None:
        filters = {
            key: query[key]
            for key in (
                'categories',
                'sort',
                'reviewed',
                'manually_added',
                'include_activity',
                'include_sensitive',
            )
        }
        filters['updated_after'] = query['updated_after'].isoformat() if query['updated_after'] else None
        try:
            position = decode_cursor(query['cursor'], kind='rest_get_memories', uid=context.uid, filters=filters)
        except ToolExecutionError:
            return None  # Let the original handler report the same validation error.
        if 'uml' in position:
            # Signed inner cursors have expiry/snapshot authority checked by
            # read_page. Never reuse a response past those independent gates.
            return None
    budget = parameters.get('budget')
    cached = cached_list_response(
        request,
        response,
        uid=context.uid,
        context=context,
        query=query,
        max_documents=budget.max_documents if budget is not None else None,
        budget=budget,
    )
    if cached is not None and request.url.path in {'/v1/dev/user/memories', '/v1/mcp/memories'}:
        # The released wire models omit evidence. Re-read the source if this owner
        # has any markers or if absence cannot be confirmed.
        try:
            if bytes(cached.body) != b'[]' and has_markers(context.uid, budget=budget):
                return None
        except ConversationMarkersUnavailable:
            return None
    return cached


def developer_conversation_list_budget(
    request: Request | None, response: Response | None, context: Any = None
) -> ListReadBudget | None:
    """Bound every Developer API conversation-list read, including its first page."""
    if not lever_enabled('OMI_DEV_CONVERSATION_LIST_BUDGET_ENABLED'):
        return None
    budget = list_read_budget_for_request(
        request, route='developer-conversations', owner_uid=getattr(context, 'uid', None), context=context
    )
    if response is not None:
        response.headers['X-Pagination-Guidance'] = (
            'Prefer cursor with offset=0, include_transcript=false and no folder/starred filter; '
            'use date windows for transcript/folder/starred reads. Truncated pages are incomplete.'
        )
    return budget


def developer_conversation_page(
    read: Callable, uid: str, limit: int, offset: int, *, include_transcript: bool, cursor_page: dict, **kwargs: Any
) -> list[dict]:
    """Recover an offset transcript scan before disclosure and speaker enrichment."""
    budget = kwargs.get('budget')
    retried = False
    while True:
        rows = read(uid, limit, offset, cursor_page=cursor_page, **kwargs)
        if not include_transcript or not offset or budget is None:
            return rows
        # A checked checkpoint (including hidden rows) can resume at the storage
        # offset. Finish the normal visibility checks and keep the page truncated.
        if not budget.resume_after_query_deadline(
            partial=bool(cursor_page.get('storage_rows')),
            can_retry=not retried and not rows and budget.remaining_documents > offset,
        ):
            return rows
        # No progress. Re-read the same window once, paying the offset again.
        cursor_page.clear()
        retried = True


def validate_developer_action_items(action_items: list[Any], response_model: Any, uid: str, log: Any) -> list[Any]:
    """Preserve per-row validation and locked-item filtering before cache serialization."""
    valid_action_items = []
    for item in action_items:
        if not isinstance(item, dict) or not item.get('id'):
            observe_action_items_rows('invalid')
            log.warning('Skipping malformed action item in Developer API action-item list')
            continue
        if item.get('is_locked', False):
            observe_action_items_rows('locked')
            continue
        try:
            valid_action_items.append(response_model.model_validate(item))
        except ValidationError as e:
            observe_action_items_rows('invalid')
            invalid_fields = [err['loc'][0] for err in e.errors() if err.get('loc')]
            log.warning(
                f"Skipping invalid action item doc {item.get('id', 'unknown')} for uid {uid}: "
                f"missing/invalid fields {invalid_fields}"
            )
            continue
    return valid_action_items


def clamp_list_page(offset: int, limit: int, maximum: int) -> tuple[int, int]:
    return max(0, offset), max(1, min(limit, maximum))
