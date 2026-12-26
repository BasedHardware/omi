"""Batch-arrival dispatch of realtime transcript webhooks and apps (SCA-3363).

Under mobile local preview and server-batch-only capture no cloud live STT stream runs, so the
developer ``realtime_transcript`` webhook and enabled realtime (``transcript_processed``) apps
received nothing. Once projection commits a unit part, this module sends that part's newly
committed segments (the assignment's survivors) to those sinks, at no extra STT cost.

- Mac recordings transcribed on the device reach the server only as a finished upload
  (``POST /v1/conversations/from-segments``); ``dispatch_uploaded_transcript`` sends those once, whole.
- Users without a consumer pay two Redis reads (webhook toggle, enabled-app set) and nothing else.
- Skips: kill switch (``BATCH_REALTIME_WEBHOOK_DISPATCH_ENABLED`` via ``config.policy.kill_switch``),
  locked rows or bindings, redrives, captures older than ``MAX_AGE_SECONDS`` (two hours), and
  record-origin parts whose capture a live STT stream already delivered (no ``server_batch_only``).
- Delivery runs on one lazily started daemon event loop with at most 64 parts in flight, so a
  slow partner endpoint never holds a projection worker, and loop-bound HTTP clients stay valid.
- App shutdown awaits ``drain_batch_realtime_webhooks`` before the shared executors close at
  interpreter exit: new parts are refused (``dropped_shutdown``) and in-flight ones get
  ``DRAIN_TIMEOUT_SECONDS``, after which they are cancelled.
- A Redis ``SET NX`` claim per ``(segment_id, part_index)`` makes delivery at most once.
"""

from __future__ import annotations

import asyncio
import atexit
import logging
import threading
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import datetime, timezone
from typing import Any, cast

from prometheus_client import Counter

from config.policy.kill_switches import kill_switch
from config.server_batch import MARKER as SERVER_BATCH_ONLY
from database.batch_realtime_webhook_claims import try_claim_batch_realtime_webhook_delivery
from database.redis_db import get_enabled_apps, get_user_webhook_db, user_webhook_status_db
from models.transcript_segment import transcript_segment_for_client
from models.users import WebhookType, webhook_url_from_setting
from utils.app_integrations import trigger_realtime_integrations
from utils.apps import get_available_apps
from utils.conversations import transcript_delivery
from utils import live_delivery_metrics
from utils.executors import db_executor, run_blocking
from utils.journey_metrics_contract import ClientKind, resolve_client_kind
from utils.observability.reasons import BatchRealtimeWebhookOutcome, ReasonFamily, reason_label
from utils.webhooks import realtime_transcript_webhook

logger = logging.getLogger(__name__)

MAX_AGE_SECONDS = 7200.0
# The Mac app names a session this way only when it never had an id for a live socket.
ON_DEVICE_SESSION_PREFIX = 'macos-local-'
MAX_IN_FLIGHT = 64
# Cloud Run kills ten seconds after SIGTERM; earlier shutdown drains spend part of that.
DRAIN_TIMEOUT_SECONDS = 3.0

OMI_BATCH_REALTIME_WEBHOOK_DISPATCH_TOTAL = Counter(
    'omi_batch_realtime_webhook_dispatch_total',
    'Batch-projected realtime webhook and app dispatches by bounded outcome',
    ['outcome'],
)


def batch_realtime_webhook_dispatch_enabled() -> bool:
    """Kill switch, on by default."""
    return kill_switch('BATCH_REALTIME_WEBHOOK_DISPATCH_ENABLED', log=False)


def _record(outcome: BatchRealtimeWebhookOutcome) -> str:
    try:
        OMI_BATCH_REALTIME_WEBHOOK_DISPATCH_TOTAL.labels(
            outcome=reason_label(ReasonFamily.BATCH_REALTIME_WEBHOOK, outcome, BatchRealtimeWebhookOutcome)
        ).inc()
    except Exception:  # noqa: BLE001 - telemetry never interrupts projection
        pass
    return outcome.value


def _realtime_app_count(uid: str) -> int:
    return sum(
        bool(
            app.enabled
            and app.triggers_realtime()
            and app.external_integration
            and app.external_integration.webhook_url
        )
        for app in get_available_apps(uid, enabled_only=True)
    )


def _server_batch_only(job: Mapping[str, Any] | None, conversation: Mapping[str, Any] | None) -> bool:
    # Same marker placement as config.server_batch.owned: top level or external_data.
    for row in (job or {}, conversation or {}):
        external = row.get('external_data')
        if row.get(SERVER_BATCH_ONLY) is True or (
            isinstance(external, Mapping) and external.get(SERVER_BATCH_ONLY) is True
        ):
            return True
    return False


async def _deliver(
    *,
    uid: str,
    conversation_id: str | None,
    segments: list[dict[str, Any]],
    segment_id: str,
    part_index: int,
    source: str | None,
    client_kind: ClientKind,
    has_dev_webhook: bool,
    has_enabled_apps: bool,
    session_id: str | None = None,
) -> str:
    app_count = 0
    if has_enabled_apps:
        try:
            app_count = await run_blocking(db_executor, _realtime_app_count, uid)
        except Exception as exc:  # noqa: BLE001 - an app lookup failure still lets the dev webhook go
            logger.warning('batch realtime app lookup failed type=%s', type(exc).__name__)
    if not has_dev_webhook and not app_count:
        return _record(BatchRealtimeWebhookOutcome.SKIPPED_NO_CONSUMER)
    with live_delivery_metrics.observe() as check:
        allowed = await run_blocking(
            db_executor, transcript_delivery.allowed, uid, conversation_id, session_id, False, True, segments
        )
    if not allowed:
        for sink, count in (('app', app_count), ('developer', int(has_dev_webhook))):
            live_delivery_metrics.record(sink, len(segments) * count, check.outcome)
        return _record(BatchRealtimeWebhookOutcome.SKIPPED_LOCKED)
    if not await run_blocking(db_executor, try_claim_batch_realtime_webhook_delivery, segment_id, part_index):
        return _record(BatchRealtimeWebhookOutcome.SKIPPED_DEDUPE)
    _record(BatchRealtimeWebhookOutcome.DISPATCHED)

    async def run(sink: str, call: Awaitable[Any]) -> None:
        try:
            await call
        except Exception as exc:  # noqa: BLE001 - one sink's failure never cancels the other
            logger.error('batch realtime %s dispatch failed type=%s', sink, type(exc).__name__)

    calls = []
    if app_count:
        calls.append(
            run(
                'integrations',
                trigger_realtime_integrations(
                    uid, segments, conversation_id, source=source, client_kind=client_kind, session_id=session_id
                ),
            )
        )
    if has_dev_webhook:
        calls.append(
            run(
                'webhook',
                realtime_transcript_webhook(
                    uid, segments, conversation_id=conversation_id, client_kind=client_kind, session_id=session_id
                ),
            )
        )
    await asyncio.gather(*calls)
    return 'dispatched'


class _Dispatcher:
    """One daemon event loop for sync projection workers, with a hard in-flight cap."""

    def __init__(self, max_in_flight: int = MAX_IN_FLIGHT) -> None:
        self._max_in_flight = max_in_flight
        self._lock = threading.Lock()
        self._in_flight = 0
        self._closed = False
        self._tasks: set[asyncio.Task[None]] = set()  # touched only on the dispatcher loop
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None

    @property
    def closed(self) -> bool:
        return self._closed

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        # Caller holds self._lock.
        if self._loop is not None and self._thread is not None and self._thread.is_alive():
            return self._loop
        loop = asyncio.new_event_loop()
        thread = threading.Thread(target=loop.run_forever, name='batch-realtime-webhooks', daemon=True)
        thread.start()
        if self._thread is None:
            atexit.register(self.shutdown)
        self._loop, self._thread = loop, thread
        return loop

    def _release(self) -> None:
        with self._lock:
            self._in_flight = max(0, self._in_flight - 1)

    async def _guarded(self, coro_factory: Callable[[], Awaitable[Any]]) -> None:
        try:
            await coro_factory()
        except Exception as exc:  # noqa: BLE001 - detached work logs, never raises
            logger.error('batch realtime webhook task failed type=%s', type(exc).__name__)
        finally:
            self._release()

    def _start(self, coro_factory: Callable[[], Awaitable[Any]]) -> None:
        # On the dispatcher loop, in submission order, so a later drain sees this task.
        task = asyncio.get_running_loop().create_task(self._guarded(coro_factory))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def submit(self, coro_factory: Callable[[], Awaitable[Any]]) -> bool:
        """False when the cap is full or shutdown has begun (``closed``)."""
        with self._lock:
            if self._closed or self._in_flight >= self._max_in_flight:
                return False
            # Queued under the lock: a drain either finds this part on the loop or refuses it.
            self._ensure_loop().call_soon_threadsafe(self._start, coro_factory)
            self._in_flight += 1
        return True

    async def _settle(self, timeout: float) -> int:
        """Runs on the dispatcher loop: wait for in-flight parts, then cancel what is left."""
        tasks = set(self._tasks)
        if not tasks:
            return 0
        _, pending = await asyncio.wait(tasks, timeout=timeout)
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.wait(pending, timeout=0.5)
            logger.warning('batch realtime webhook drain timed out cancelled=%d', len(pending))
        return len(pending)

    async def drain(self, timeout: float = DRAIN_TIMEOUT_SECONDS) -> int:
        """Refuse new parts, give in-flight ones ``timeout`` seconds, cancel the rest; returns parts cancelled."""
        with self._lock:
            self._closed = True
            loop = self._loop if self._thread is not None and self._thread.is_alive() else None
        cancelled = 0
        if loop is not None and not loop.is_closed():
            try:
                settled = asyncio.run_coroutine_threadsafe(self._settle(timeout), loop)
                cancelled = await asyncio.wait_for(asyncio.wrap_future(settled), timeout + 1.0)
            except Exception as exc:  # noqa: BLE001 - shutdown continues whatever the drain hit
                logger.warning('batch realtime webhook drain failed type=%s', type(exc).__name__)
        self._stop_loop(join_timeout=None)
        return cancelled

    def _stop_loop(self, join_timeout: float | None) -> None:
        with self._lock:
            loop, thread = self._loop, self._thread
            self._loop = None
        if loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(loop.stop)
        if join_timeout is not None and thread is not None and thread.is_alive():
            thread.join(timeout=join_timeout)

    def shutdown(self) -> None:
        with self._lock:
            self._closed = True
        self._stop_loop(join_timeout=2.0)


_dispatcher = _Dispatcher()


async def drain_batch_realtime_webhooks(timeout: float = DRAIN_TIMEOUT_SECONDS) -> int:
    """App-shutdown hook: deliveries borrow ``db_executor``, which interpreter exit shuts down."""
    return await _dispatcher.drain(timeout)


def _queue(
    *,
    uid: str,
    conversation_id: str | None,
    segments: Sequence[Any],
    segment_id: str,
    part_index: int,
    source: str | None,
    client_kind: ClientKind,
    submit_fn: Callable[[Callable[[], Awaitable[Any]]], bool] | None,
    session_id: str | None = None,
) -> str:
    """Submit one delivery when the owner has a consumer."""
    has_dev_webhook = bool(user_webhook_status_db(uid, WebhookType.realtime_transcript)) and bool(
        webhook_url_from_setting(
            WebhookType.realtime_transcript, get_user_webhook_db(uid, WebhookType.realtime_transcript)
        )
    )
    has_enabled_apps = bool(get_enabled_apps(uid))
    if not has_dev_webhook and not has_enabled_apps:
        return _record(BatchRealtimeWebhookOutcome.SKIPPED_NO_CONSUMER)

    client_segments = [transcript_segment_for_client(seg) for seg in segments if isinstance(seg, Mapping)]
    if not client_segments:
        return _record(BatchRealtimeWebhookOutcome.SKIPPED_EMPTY)

    def make() -> Awaitable[str]:
        return _deliver(
            uid=uid,
            conversation_id=conversation_id,
            segments=client_segments,
            segment_id=segment_id,
            part_index=part_index,
            source=source,
            client_kind=client_kind,
            has_dev_webhook=has_dev_webhook,
            has_enabled_apps=has_enabled_apps,
            session_id=session_id,
        )

    if not (submit_fn or _dispatcher.submit)(make):
        if _dispatcher.closed:
            return _record(BatchRealtimeWebhookOutcome.DROPPED_SHUTDOWN)
        return _record(BatchRealtimeWebhookOutcome.DROPPED_FULL)
    return 'queued'


def dispatch_batch_realtime_webhooks(
    binding: Any,
    segment_id: str,
    part_index: int,
    part: Any,
    assigned: Sequence[Any],
    receipt: Mapping[str, Any] | None,
    job: Mapping[str, Any] | None,
    entry: Mapping[str, Any] | None,
    now: float,
    *,
    submit_fn: Callable[[Callable[[], Awaitable[Any]]], bool] | None = None,
) -> str:
    """Queue best-effort delivery of one committed part's segments; never raises into projection.

    ``assigned`` is ``assign_sync_conversation``'s ``(conversation, created, survivors)``.
    """
    try:
        uid = binding.owner_id
        conversation = assigned[0] if assigned and isinstance(assigned[0], Mapping) else None
        segments = assigned[2] if len(assigned) > 2 else None
        if not batch_realtime_webhook_dispatch_enabled():
            return _record(BatchRealtimeWebhookOutcome.SKIPPED_DISABLED)
        if not uid or not segments:
            return _record(BatchRealtimeWebhookOutcome.SKIPPED_EMPTY)
        if binding.is_locked or (conversation or {}).get('is_locked') is True:
            return _record(BatchRealtimeWebhookOutcome.SKIPPED_LOCKED)
        if (entry or {}).get('projection_redriven_at') or (receipt or {}).get('silent_redrive') is True:
            return _record(BatchRealtimeWebhookOutcome.SKIPPED_REDRIVE)
        if binding.record_origin and not _server_batch_only(job, conversation):
            return _record(BatchRealtimeWebhookOutcome.SKIPPED_LIVE_COVERED)
        capture_end = float(part.capture_at) + max(0.0, float(part.duration_seconds or 0.0))
        if float(now) - capture_end > MAX_AGE_SECONDS:
            return _record(BatchRealtimeWebhookOutcome.SKIPPED_STALE)

        return _queue(
            uid=uid,
            conversation_id=(receipt or {}).get('conversation_id') or (conversation or {}).get('id'),
            segments=segments,
            segment_id=segment_id,
            part_index=part_index,
            source=binding.source,
            client_kind=resolve_client_kind(x_app_platform=binding.client_platform, user_agent=None),
            submit_fn=submit_fn,
        )
    except Exception as exc:  # noqa: BLE001 - projection correctness and progress always win
        logger.warning('batch realtime webhook dispatch skipped on error type=%s', type(exc).__name__)
        return _record(BatchRealtimeWebhookOutcome.ERROR)


def dispatch_uploaded_transcript(
    uid: str,
    conversation: Any,
    session_id: str,
    client_kind: str,
    *,
    now: datetime | None = None,
    submit_fn: Callable[[Callable[[], Awaitable[Any]]], bool] | None = None,
) -> str:
    """Queue one delivery of a stored on-device Mac upload's segments; never raises into the upload.

    Only ``ON_DEVICE_SESSION_PREFIX`` proves the words are new. Any other upload can hold words a live socket already
    delivered: a Mac cloud session keeps its live id, and Windows gives a rescued live session a new one.
    """
    try:
        if not session_id.startswith(ON_DEVICE_SESSION_PREFIX):
            return 'not_on_device'
        if not batch_realtime_webhook_dispatch_enabled():
            return _record(BatchRealtimeWebhookOutcome.SKIPPED_DISABLED)
        if getattr(conversation, 'is_locked', False):
            return _record(BatchRealtimeWebhookOutcome.SKIPPED_LOCKED)
        ended = conversation.finished_at or conversation.started_at
        if ((now or datetime.now(timezone.utc)) - ended).total_seconds() > MAX_AGE_SECONDS:
            return _record(BatchRealtimeWebhookOutcome.SKIPPED_STALE)
        return _queue(
            uid=uid,
            conversation_id=conversation.id,
            session_id=session_id,
            segments=[segment.model_dump() for segment in conversation.transcript_segments],
            segment_id=f'upload:{conversation.id}',
            part_index=0,
            source=conversation.source.value if conversation.source else None,
            client_kind=cast(ClientKind, client_kind),
            submit_fn=submit_fn,
        )
    except Exception as exc:  # noqa: BLE001 - the stored transcript always wins
        logger.warning('uploaded transcript webhook dispatch skipped on error type=%s', type(exc).__name__)
        return _record(BatchRealtimeWebhookOutcome.ERROR)
