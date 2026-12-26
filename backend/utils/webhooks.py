import asyncio
import json
import os
import re
import sys
import uuid
from datetime import datetime, timezone
from functools import partial
from typing import Iterable, List, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from weakref import WeakValueDictionary

import httpx

from database.conversation_markers import ConversationMarkersUnavailable, deleted_ids
from database.redis_db import (
    get_user_webhook_db,
    user_webhook_status_db,
    disable_user_webhook_db,
    initialize_user_webhook_status_db,
)
from database.webhook_health import (
    record_dev_webhook_failure,
    record_dev_webhook_success,
    enqueue_dev_webhook_dlq,
    _DEV_FAILURE_THRESHOLD,
)
from models.conversation import Conversation
from models.transcript_segment import transcript_segment_for_client
from models.users import WebhookType, webhook_url_from_setting
from utils.conversations.render import populate_speaker_names, populate_folder_names
from utils.conversations.render import conversation_to_dict, redact_conversation_for_integration
from utils.conversations import transcript_delivery
from utils.delivery_guard import PerAttempt
from utils import live_delivery_metrics
from utils.executors import db_executor, run_blocking
from utils.http_client import (
    UnsafeWebhookURLError,
    get_pinned_delivery_client,
    get_webhook_circuit_breaker,
    get_webhook_semaphore,
    safe_request_targets,
)
from utils.journey_metrics_contract import ClientKind, bounded_client_kind, resolve_client_kind
from utils.observability.journeys import ClientJourneyAttempt
from utils.notifications import send_notification
import logging

logger = logging.getLogger(__name__)

_DEV_WEBHOOK_RETRY_DELAYS = (1.0, 5.0, 30.0)

# Deterministic rejections will not change on a repeat post — retrying a 400
# can only reproduce it. 408 and 429 are the transient 4xx members and keep
# the retry schedule. (2026-09-05: one dead developer webhook endpoint
# returning 400 produced 3,282 delivery attempts in 30 minutes because every
# delivery walked the full 4-attempt schedule.)
_DEV_WEBHOOK_NO_RETRY_STATUSES = frozenset(range(400, 500)) - {408, 429}


class _SourceRemoved(RuntimeError):
    pass


def _check_webhook_source(uid, conversation_id, summary):
    if conversation_id is not None and (
        deleted_ids(uid, [conversation_id]) or not transcript_delivery.allowed(uid, conversation_id)
    ):
        raise _SourceRemoved()
    if summary is not None and not transcript_delivery.summary_allowed(uid, summary):
        raise _SourceRemoved()


def _is_privacy_blocked(exc: BaseException) -> bool:
    """True when an outbound webhook call was refused by the batch privacy authority."""
    if isinstance(exc, (_SourceRemoved, ConversationMarkersUnavailable)):
        return True
    mod = sys.modules.get('database.batch_pipeline_privacy')
    blocked_cls = getattr(mod, 'BatchPrivacyBlocked', None)
    return isinstance(blocked_cls, type) and isinstance(exc, blocked_cls)


def _is_deterministic_rejection(status_code: int) -> bool:
    return status_code in _DEV_WEBHOOK_NO_RETRY_STATUSES


_AUDIO_BYTES_WEBHOOK_CHUNK_SECONDS = 1
_AUDIO_BYTES_WEBHOOK_MIN_SAMPLE_RATE = 1000
_AUDIO_BYTES_WEBHOOK_MAX_SAMPLE_RATE = 192000
_HTTP_WEBHOOK_URL_RE = re.compile(
    r'^https?://'
    r'(?:'
    r'(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,}|'
    r'localhost|'
    r'\d{1,3}(?:\.\d{1,3}){3}|'
    r'\[[0-9a-fA-F:.]+\]'
    r')'
    r'(?::\d{1,5})?'
    r'(?:[/?#][^\s]*)?$',
    re.IGNORECASE,
)
_UID_RE = re.compile(r'^[A-Za-z0-9_-]{1,128}$')
_SAMPLE_RATE_RE = re.compile(r'^[1-9]\d{2,5}$')

_audio_bytes_send_locks: dict[str, asyncio.Lock] = {}
_audio_bytes_send_locks_guard = asyncio.Lock()
_button_event_send_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
_button_event_send_locks_guard = asyncio.Lock()


async def _get_audio_bytes_send_lock(uid: str) -> asyncio.Lock:
    async with _audio_bytes_send_locks_guard:
        lock = _audio_bytes_send_locks.get(uid)
        if lock is None:
            lock = asyncio.Lock()
            _audio_bytes_send_locks[uid] = lock
        return lock


async def _get_button_event_send_lock(uid: str, device_id: str) -> asyncio.Lock:
    key = f'{uid}:{device_id}'
    async with _button_event_send_locks_guard:
        lock = _button_event_send_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            _button_event_send_locks[key] = lock
        return lock


def _is_valid_audio_bytes_webhook_url(url: str) -> bool:
    if not url or not isinstance(url, str):
        return False
    candidate = url.strip()
    if not _HTTP_WEBHOOK_URL_RE.fullmatch(candidate):
        return False
    try:
        parts = urlsplit(candidate)
    except ValueError:
        return False
    return parts.scheme in ('http', 'https') and bool(parts.netloc)


def _is_valid_audio_bytes_payload_fields(uid: str, sample_rate: int) -> bool:
    if not isinstance(uid, str) or not _UID_RE.fullmatch(uid):
        return False
    if not isinstance(sample_rate, int) or isinstance(sample_rate, bool):
        return False
    if not _SAMPLE_RATE_RE.fullmatch(str(sample_rate)):
        return False
    return _AUDIO_BYTES_WEBHOOK_MIN_SAMPLE_RATE <= sample_rate <= _AUDIO_BYTES_WEBHOOK_MAX_SAMPLE_RATE


def _audio_bytes_chunk_size(sample_rate: int) -> int:
    return max(sample_rate, 1) * 2 * _AUDIO_BYTES_WEBHOOK_CHUNK_SECONDS


def _iter_audio_bytes_chunks(data: bytearray | bytes, sample_rate: int) -> Iterable[bytes]:
    chunk_size = _audio_bytes_chunk_size(sample_rate)
    raw = memoryview(data)
    for start in range(0, len(raw), chunk_size):
        yield bytes(raw[start : start + chunk_size])


def _get_dev_webhook_retry_delays() -> tuple[float, ...]:
    raw_delays = os.getenv('DEV_WEBHOOK_RETRY_DELAYS')
    if raw_delays is None:
        return _DEV_WEBHOOK_RETRY_DELAYS
    try:
        return tuple(float(delay.strip()) for delay in raw_delays.split(',') if delay.strip())
    except ValueError:
        logger.warning(f'Invalid DEV_WEBHOOK_RETRY_DELAYS={raw_delays!r}; using default schedule')
        return _DEV_WEBHOOK_RETRY_DELAYS


def _append_query_params(url: str, params: dict) -> str:
    parts = urlsplit(url)
    param_keys = {key for key, value in params.items() if value is not None}
    query_items = [
        (key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True) if key not in param_keys
    ]
    query_items.extend((key, str(value)) for key, value in params.items() if value is not None)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query_items), parts.fragment))


def _redact_webhook_url(url: str) -> str:
    """Keep the destination visible without logging URL credentials or query secrets."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return '<invalid webhook URL>'
    return urlunsplit((parts.scheme, parts.netloc.rsplit('@', 1)[-1], parts.path, '', ''))


async def _post_dev_webhook(
    webhook_name: str,
    webhook_url: str,
    *,
    upload_session: Optional[str] = None,
    retry_delays: Optional[tuple[float, ...]] = None,
    idempotency_key: Optional[str] = None,
    dlq_uid: Optional[str] = None,
    conversation_id: Optional[str] = None,
    **request_kwargs,
):
    if retry_delays is None:
        retry_delays = _get_dev_webhook_retry_delays()

    headers = dict(request_kwargs.pop('headers', {}) or {})
    headers.setdefault('Idempotency-Key', idempotency_key or str(uuid.uuid4()))
    request_kwargs['headers'] = headers

    summary = None
    if webhook_name == 'day_summary_webhook':
        summary = (request_kwargs.get('json') or {}).get('summary_json') or {}

    async def check_source():
        if conversation_id is not None or summary is not None:
            await run_blocking(db_executor, _check_webhook_source, dlq_uid, conversation_id, summary)

    client = get_pinned_delivery_client()
    attempts = len(retry_delays) + 1
    last_response = None
    last_exception = None
    log_url = _redact_webhook_url(webhook_url)

    async def check_attempt():
        if webhook_name in ('realtime_transcript_webhook', 'send_audio_bytes_developer_webhook'):
            if not await run_blocking(
                db_executor, transcript_delivery.allowed, dlq_uid, conversation_id, upload_session, False, True
            ):
                raise _SourceRemoved()
            return
        if conversation_id is None and summary is None and dlq_uid is not None:
            if not await run_blocking(db_executor, transcript_delivery.account_allowed, dlq_uid):
                raise _SourceRemoved()
        await check_source()

    for attempt_index in range(attempts):
        attempt_number = attempt_index + 1
        failure_reason = None
        try:
            async with get_webhook_semaphore():
                try:
                    pinned_targets = await run_blocking(db_executor, safe_request_targets, webhook_url)
                except (UnsafeWebhookURLError, ValueError):
                    # Treat invalid stored targets like a deterministic rejection:
                    # no network or retries, with the existing DLQ/health path.
                    last_response = httpx.Response(400)
                    last_exception = None
                    break
                response = None
                connect_error = None
                for pinned_url, pin_kwargs in pinned_targets:
                    attempt_kwargs = dict(request_kwargs)
                    attempt_kwargs['headers'] = {key: value for key, value in headers.items() if key.lower() != 'host'}
                    attempt_kwargs['headers'].update(pin_kwargs['headers'])
                    attempt_kwargs['extensions'] = {
                        **(request_kwargs.get('extensions') or {}),
                        **pin_kwargs['extensions'],
                    }
                    attempt_kwargs['follow_redirects'] = False
                    await check_attempt()
                    try:
                        response = await client.post(pinned_url, **attempt_kwargs)
                    except Exception as exc:
                        if _is_privacy_blocked(exc):
                            raise
                        # Try the next safe resolved address before giving up
                        # on this attempt: dual-stack or multi-A records would
                        # otherwise see avoidable delivery outages.
                        logger.info(
                            f'{webhook_name}: pinned target unreachable reason={type(exc).__name__} '
                            f'attempt={attempt_number}/{attempts}; trying next resolved address'
                        )
                        connect_error = exc
                        response = None
                        continue
                    if 200 <= response.status_code < 300 or _is_deterministic_rejection(response.status_code):
                        break
                if response is None:
                    # Every safe address failed to connect.
                    raise connect_error or httpx.ConnectError('all pinned addresses failed')
                last_response = response
                last_exception = None
                if 200 <= response.status_code < 300:
                    logger.debug(
                        f'{webhook_name}: delivery succeeded status={response.status_code} '
                        f'attempt={attempt_number}/{attempts} url={log_url}'
                    )
                    if webhook_name == 'realtime_transcript_webhook':
                        live_delivery_metrics.outcome('delivered')
                    await check_attempt()
                    return response
                failure_reason = f'HTTP {response.status_code}'
                if _is_deterministic_rejection(response.status_code):
                    # Deterministic rejection: a repeat post cannot converge. Fall
                    # through to the final handling below (ERROR log + DLQ) with
                    # this response as the last one — DLQ, circuit breaker, and
                    # auto-disable all fire off the final response unchanged.
                    break
        except Exception as e:
            if _is_privacy_blocked(e):
                raise
            last_response = None
            last_exception = e
            failure_reason = type(e).__name__

        if attempt_index < len(retry_delays):
            delay = retry_delays[attempt_index]
            logger.warning(
                f'{webhook_name}: delivery failed reason={failure_reason} '
                f'attempt={attempt_number}/{attempts}; retrying in {delay:g}s'
            )
            await asyncio.sleep(delay)

    # A marker may have appeared during the last attempt. Do not retain its payload for replay.
    await check_attempt()
    if last_response is not None:
        logger.error(
            f'{webhook_name}: delivery failed status={last_response.status_code} attempts={attempts} url={log_url}'
        )
        await run_blocking(
            db_executor,
            enqueue_dev_webhook_dlq,
            webhook_name=webhook_name,
            webhook_url=webhook_url,
            status_code=last_response.status_code,
            error=f'HTTP {last_response.status_code}',
            idempotency_key=headers.get('Idempotency-Key'),
            uid=dlq_uid,
            payload=request_kwargs.get('json'),
        )
        return last_response

    if last_exception is None:
        raise RuntimeError(f'{webhook_name}: delivery failed without a response or exception')
    logger.error(f'{webhook_name}: delivery failed error={type(last_exception).__name__} attempts={attempts}')
    await run_blocking(
        db_executor,
        enqueue_dev_webhook_dlq,
        webhook_name=webhook_name,
        webhook_url=webhook_url,
        status_code=0,
        error=type(last_exception).__name__,
        idempotency_key=headers.get('Idempotency-Key'),
        uid=dlq_uid,
        payload=request_kwargs.get('json'),
    )
    raise last_exception


async def _handle_dev_webhook_disable(uid: str, wtype: str, should_disable: bool, *, before_send=None):
    if should_disable:
        before_send = before_send or partial(transcript_delivery.account_allowed, uid)
        if not await run_blocking(db_executor, before_send):
            return
        logger.warning(
            f'Dev webhook auto-disabled: uid={uid} type={wtype} after {_DEV_FAILURE_THRESHOLD} consecutive failures'
        )
        await run_blocking(db_executor, disable_user_webhook_db, uid, wtype)
        wtype_str = wtype.value if hasattr(wtype, 'value') else str(wtype)
        await run_blocking(
            db_executor,
            send_notification,
            uid,
            'Developer Webhook Auto-Disabled',
            f'Your {wtype_str} webhook has been auto-disabled after {_DEV_FAILURE_THRESHOLD} consecutive failures. '
            'Please fix your endpoint and re-enable it from developer settings.',
            before_send=PerAttempt(before_send) if before_send else None,
        )


def _build_conversation_webhook_payload_sync(uid: str, memory: Conversation) -> dict:
    payload = redact_conversation_for_integration(conversation_to_dict(memory))
    populate_speaker_names(uid, [payload])
    populate_folder_names(uid, [payload])
    return payload


async def _authorize_unsent_dispatch() -> None:
    """Run the batch-privacy dispatch check a post would have run, for a payload stored instead of sent.

    The check normally runs inside httpx's send hook; a DLQ write never reaches it.
    Raises BatchPrivacyBlocked when the active permit refuses dispatch.
    """
    mod = sys.modules.get('database.batch_privacy_cert')
    dispatch = getattr(mod, '_DISPATCH', None)
    permit = dispatch.get() if dispatch is not None else None
    if permit is None:
        return
    hold = await permit.at_dispatch_async()
    if hold is not None:
        hold.close()


async def _enqueue_conversation_created_dlq_on_open_circuit(uid: str, memory: Conversation, webhook_url: str):
    """Keep a conversation skipped by an open circuit breaker replayable.

    Failed deliveries reach the DLQ inside ``_post_dev_webhook``; a skip by the
    open breaker never gets there, so without this the conversation is lost.
    """
    try:
        await _authorize_unsent_dispatch()
        payload = await run_blocking(db_executor, _build_conversation_webhook_payload_sync, uid, memory)
        await run_blocking(db_executor, _check_webhook_source, uid, memory.id, None)
    except Exception as e:
        if _is_privacy_blocked(e):
            logger.info(f'memory_created_webhook: skipped by privacy authority ({type(e).__name__})')
        else:
            logger.warning(f'memory_created_webhook: DLQ payload build failed ({type(e).__name__})')
        return
    await run_blocking(
        db_executor,
        enqueue_dev_webhook_dlq,
        webhook_name='memory_created_webhook',
        webhook_url=webhook_url,
        status_code=0,
        error='circuit_open',
        idempotency_key=str(uuid.uuid4()),
        uid=uid,
        payload=payload,
    )


async def conversation_created_webhook(uid, memory: Conversation):
    if memory.is_locked or getattr(memory, 'v3_quiet_repair', False) is True:
        return

    toggled = await run_blocking(db_executor, user_webhook_status_db, uid, WebhookType.memory_created)

    if toggled:
        webhook_url = await run_blocking(db_executor, get_user_webhook_db, uid, WebhookType.memory_created)
        if not webhook_url:
            return
        webhook_url = _append_query_params(webhook_url, {'uid': uid})
        journey_attempt = ClientJourneyAttempt(
            'app_webhook_delivery',
            resolve_client_kind(x_app_platform=getattr(memory, 'client_platform', None), user_agent=None),
        )
        cb = get_webhook_circuit_breaker(webhook_url)
        if not cb.allow_request():
            journey_attempt.fail('dependency_unavailable')
            logger.info(f'memory_created_webhook: circuit breaker open for {_redact_webhook_url(webhook_url)[:80]}')
            await _enqueue_conversation_created_dlq_on_open_circuit(uid, memory, webhook_url)
            return
        try:
            payload = await run_blocking(db_executor, _build_conversation_webhook_payload_sync, uid, memory)
            response = await _post_dev_webhook(
                'memory_created_webhook',
                webhook_url,
                json=payload,
                headers={'Content-Type': 'application/json'},
                dlq_uid=uid,
                conversation_id=memory.id,
            )
            if response.status_code >= 200 and response.status_code < 300:
                journey_attempt.succeed()
                cb.record_success()
                await run_blocking(db_executor, record_dev_webhook_success, uid, WebhookType.memory_created)
            else:
                journey_attempt.fail('upstream_rejected')
                cb.record_failure()
                should_disable = await run_blocking(
                    db_executor,
                    record_dev_webhook_failure,
                    uid,
                    WebhookType.memory_created,
                    response.status_code,
                    f'HTTP {response.status_code}',
                )
                await _handle_dev_webhook_disable(
                    uid,
                    WebhookType.memory_created,
                    should_disable,
                    before_send=partial(transcript_delivery.allowed, uid, memory.id),
                )
        except Exception as e:
            if _is_privacy_blocked(e):
                cb.release_unused_probe()
                journey_attempt.fail('privacy_blocked')
                logger.info(f'memory_created_webhook: skipped by privacy authority ({type(e).__name__})')
                return
            journey_attempt.fail('upstream_timeout' if isinstance(e, TimeoutError) else 'provider_error')
            cb.record_failure()
            should_disable = await run_blocking(
                db_executor, record_dev_webhook_failure, uid, WebhookType.memory_created, 0, type(e).__name__
            )
            await _handle_dev_webhook_disable(
                uid,
                WebhookType.memory_created,
                should_disable,
                before_send=partial(transcript_delivery.allowed, uid, memory.id),
            )
            logger.error(f"Error sending memory created to developer webhook: {type(e).__name__}")
    else:
        return


async def day_summary_webhook(uid, summary: str, summary_json: Optional[dict] = None):
    """Send the daily summary to the developer webhook.

    ``summary`` is the legacy ``str(summary_data)`` Python repr field, kept
    for backward compatibility. ``summary_json`` is the same payload as a
    real JSON object — receivers should prefer it going forward; the
    legacy ``summary`` field will be deprecated in a future release.
    """
    toggled = await run_blocking(db_executor, user_webhook_status_db, uid, WebhookType.day_summary)
    if toggled:
        webhook_url = await run_blocking(db_executor, get_user_webhook_db, uid, WebhookType.day_summary)
        if not webhook_url:
            return
        webhook_url = _append_query_params(webhook_url, {'uid': uid})
        cb = get_webhook_circuit_breaker(webhook_url)
        if not cb.allow_request():
            logger.info(f'day_summary_webhook: circuit breaker open for {_redact_webhook_url(webhook_url)[:80]}')
            return
        try:
            response = await _post_dev_webhook(
                'day_summary_webhook',
                webhook_url,
                json={
                    'summary': summary,
                    'summary_json': summary_json,
                    'uid': uid,
                    'created_at': datetime.now(timezone.utc).isoformat(),
                },
                headers={'Content-Type': 'application/json'},
                dlq_uid=uid,
            )
            if response.status_code >= 200 and response.status_code < 300:
                cb.record_success()
                await run_blocking(db_executor, record_dev_webhook_success, uid, WebhookType.day_summary)
            else:
                cb.record_failure()
                should_disable = await run_blocking(
                    db_executor,
                    record_dev_webhook_failure,
                    uid,
                    WebhookType.day_summary,
                    response.status_code,
                    f'HTTP {response.status_code}',
                )
                await _handle_dev_webhook_disable(uid, WebhookType.day_summary, should_disable)
        except Exception as e:
            if _is_privacy_blocked(e):
                cb.release_unused_probe()
                return
            cb.record_failure()
            should_disable = await run_blocking(
                db_executor, record_dev_webhook_failure, uid, WebhookType.day_summary, 0, type(e).__name__
            )
            await _handle_dev_webhook_disable(uid, WebhookType.day_summary, should_disable)
            logger.error(f"Error sending day summary to developer webhook: {type(e).__name__}")
    else:
        return


async def realtime_transcript_webhook(
    uid,
    segments: List[dict],
    *,
    conversation_id: str | None = None,
    session_id: str | None = None,
    client_kind: ClientKind = 'unknown',
):
    check_recording = partial(transcript_delivery.allowed, uid, conversation_id, session_id, False, True)
    logger.debug(f"realtime_transcript_webhook {uid}")
    toggled = await run_blocking(db_executor, user_webhook_status_db, uid, WebhookType.realtime_transcript)

    if toggled:
        webhook_url = await run_blocking(db_executor, get_user_webhook_db, uid, WebhookType.realtime_transcript)
        if not webhook_url:
            return
        webhook_url = _append_query_params(webhook_url, {'uid': uid})
        with live_delivery_metrics.fragments('developer', len(segments)):
            await _send_live_transcript(
                uid, segments, conversation_id, session_id, client_kind, webhook_url, check_recording
            )


async def _send_live_transcript(uid, segments, conversation_id, session_id, client_kind, webhook_url, check_recording):
    journey_attempt = ClientJourneyAttempt('app_webhook_delivery', bounded_client_kind(client_kind))
    cb = get_webhook_circuit_breaker(webhook_url)
    if not cb.allow_request():
        journey_attempt.fail('dependency_unavailable')
        logger.info(f'realtime_transcript_webhook: circuit breaker open for {_redact_webhook_url(webhook_url)[:80]}')
        return
    try:
        response = await _post_dev_webhook(
            'realtime_transcript_webhook',
            webhook_url,
            json={'segments': [transcript_segment_for_client(s) for s in segments], 'session_id': uid},
            headers={'Content-Type': 'application/json'},
            dlq_uid=uid,
            conversation_id=conversation_id,
            upload_session=session_id,
        )
        if response.status_code >= 200 and response.status_code < 300:
            journey_attempt.succeed()
            cb.record_success()
            await run_blocking(db_executor, record_dev_webhook_success, uid, WebhookType.realtime_transcript)
            try:
                if response.status_code == 200:
                    response_data = response.json()
                    if not response_data:
                        return
                    message = response_data.get('message', '')
                    if len(message) > 5:

                        def notify_if_current():
                            if check_recording():
                                send_webhook_notification(uid, message, before_send=check_recording)

                        await run_blocking(db_executor, notify_if_current)
            except Exception:
                pass
        else:
            journey_attempt.fail('upstream_rejected')
            cb.record_failure()
            should_disable = await run_blocking(
                db_executor,
                record_dev_webhook_failure,
                uid,
                WebhookType.realtime_transcript,
                response.status_code,
                f'HTTP {response.status_code}',
            )
            await _handle_dev_webhook_disable(
                uid, WebhookType.realtime_transcript, should_disable, before_send=check_recording
            )
    except Exception as e:
        if _is_privacy_blocked(e):
            cb.release_unused_probe()
            journey_attempt.fail('privacy_blocked')
            logger.info(f'realtime_transcript_webhook: skipped by privacy authority ({type(e).__name__})')
            return
        journey_attempt.fail('upstream_timeout' if isinstance(e, TimeoutError) else 'provider_error')
        cb.record_failure()
        should_disable = await run_blocking(
            db_executor, record_dev_webhook_failure, uid, WebhookType.realtime_transcript, 0, type(e).__name__
        )
        await _handle_dev_webhook_disable(
            uid, WebhookType.realtime_transcript, should_disable, before_send=check_recording
        )
        logger.error(f"Error sending realtime transcript to developer webhook: {type(e).__name__}")


def get_audio_bytes_webhook_seconds(uid: str):
    toggled = user_webhook_status_db(uid, WebhookType.audio_bytes)
    if toggled:
        webhook_url = get_user_webhook_db(uid, WebhookType.audio_bytes)
        if not webhook_url:
            return
        parts = webhook_url.split(',')
        if len(parts) == 2:
            try:
                return int(parts[1])
            except ValueError:
                pass
        return 5
    else:
        return


async def send_audio_bytes_developer_webhook(uid: str, sample_rate: int, data: bytearray, conversation_id: str | None):
    logger.debug(f"send_audio_bytes_developer_webhook {uid}")
    if not data:
        return
    if not _is_valid_audio_bytes_payload_fields(uid, sample_rate):
        logger.warning(
            f'send_audio_bytes_developer_webhook: invalid payload fields uid={uid!r} sample_rate={sample_rate!r}'
        )
        return

    toggled = await run_blocking(db_executor, user_webhook_status_db, uid, WebhookType.audio_bytes)
    if not toggled:
        return

    webhook_setting = await run_blocking(db_executor, get_user_webhook_db, uid, WebhookType.audio_bytes)
    if not webhook_setting:
        return
    webhook_url = webhook_url_from_setting(WebhookType.audio_bytes, webhook_setting)
    if not _is_valid_audio_bytes_webhook_url(webhook_url):
        logger.warning(f'send_audio_bytes_developer_webhook: invalid webhook url for uid={uid}')
        return

    webhook_url = _append_query_params(webhook_url, {'sample_rate': sample_rate, 'uid': uid})
    cb = get_webhook_circuit_breaker(webhook_url)
    if not cb.allow_request():
        logger.info(
            f'send_audio_bytes_developer_webhook: circuit breaker open for {_redact_webhook_url(webhook_url)[:80]}'
        )
        return

    check_recording = partial(transcript_delivery.allowed, uid, conversation_id, None, False, True)
    lock = await _get_audio_bytes_send_lock(uid)
    async with lock:
        try:
            for chunk in _iter_audio_bytes_chunks(data, sample_rate):
                response = await _post_dev_webhook(
                    'send_audio_bytes_developer_webhook',
                    webhook_url,
                    conversation_id=conversation_id,
                    content=chunk,
                    headers={'Content-Type': 'application/octet-stream'},
                    dlq_uid=uid,
                )
                if not (200 <= response.status_code < 300):
                    cb.record_failure()
                    should_disable = await run_blocking(
                        db_executor,
                        record_dev_webhook_failure,
                        uid,
                        WebhookType.audio_bytes,
                        response.status_code,
                        f'HTTP {response.status_code}',
                    )
                    await _handle_dev_webhook_disable(
                        uid, WebhookType.audio_bytes, should_disable, before_send=check_recording
                    )
                    return
            cb.record_success()
            await run_blocking(db_executor, record_dev_webhook_success, uid, WebhookType.audio_bytes)
        except Exception as e:
            if _is_privacy_blocked(e):
                cb.release_unused_probe()
                return
            cb.record_failure()
            should_disable = await run_blocking(
                db_executor, record_dev_webhook_failure, uid, WebhookType.audio_bytes, 0, type(e).__name__
            )
            await _handle_dev_webhook_disable(uid, WebhookType.audio_bytes, should_disable, before_send=check_recording)
            logger.error(f"Error sending audio bytes to developer webhook: {type(e).__name__}")


async def button_event_webhook(
    uid: str,
    *,
    button_event: str,
    device_id: str,
    event_id: str,
    timestamp: str,
    session_id: Optional[str] = None,
) -> None:
    """Forward an opt-in hardware button gesture to the developer webhook (#11719)."""
    lock = await _get_button_event_send_lock(uid, device_id)
    async with lock:
        await _button_event_webhook_serialized(
            uid,
            button_event=button_event,
            device_id=device_id,
            event_id=event_id,
            timestamp=timestamp,
            session_id=session_id,
        )


async def _button_event_webhook_serialized(
    uid: str,
    *,
    button_event: str,
    device_id: str,
    event_id: str,
    timestamp: str,
    session_id: Optional[str] = None,
) -> None:
    toggled = await run_blocking(db_executor, user_webhook_status_db, uid, WebhookType.button_event)
    if not toggled:
        return
    webhook_url = await run_blocking(db_executor, get_user_webhook_db, uid, WebhookType.button_event)
    if not webhook_url:
        return
    webhook_url = _append_query_params(webhook_url, {'uid': uid})
    cb = get_webhook_circuit_breaker(webhook_url)
    if not cb.allow_request():
        logger.info(f'button_event_webhook: circuit breaker open for {_redact_webhook_url(webhook_url)[:80]}')
        return
    payload = {
        'event_type': 'button_event',
        'button_event': button_event,
        'device_id': device_id,
        'event_id': event_id,
        'timestamp': timestamp,
        'session_id': session_id,
    }
    try:
        response = await _post_dev_webhook(
            'button_event_webhook',
            webhook_url,
            json=payload,
            headers={'Content-Type': 'application/json'},
            idempotency_key=event_id,
            dlq_uid=uid,
        )
        if 200 <= response.status_code < 300:
            cb.record_success()
            await run_blocking(db_executor, record_dev_webhook_success, uid, WebhookType.button_event)
        else:
            cb.record_failure()
            should_disable = await run_blocking(
                db_executor,
                record_dev_webhook_failure,
                uid,
                WebhookType.button_event,
                response.status_code,
                f'HTTP {response.status_code}',
            )
            await _handle_dev_webhook_disable(uid, WebhookType.button_event, should_disable)
    except Exception as e:
        if _is_privacy_blocked(e):
            cb.release_unused_probe()
            return
        cb.record_failure()
        should_disable = await run_blocking(
            db_executor, record_dev_webhook_failure, uid, WebhookType.button_event, 0, type(e).__name__
        )
        await _handle_dev_webhook_disable(uid, WebhookType.button_event, should_disable)
        logger.error(f'Error sending button_event developer webhook: {type(e).__name__}')


def webhook_first_time_setup(uid: str, wType: WebhookType) -> bool:
    url = webhook_url_from_setting(wType, get_user_webhook_db(uid, wType))
    return initialize_user_webhook_status_db(uid, wType, bool(url))


def send_webhook_notification(user_id: str, message: str, *, before_send=None):
    send_notification(
        user_id, "Webhook" + ' says', message, before_send=PerAttempt(before_send) if before_send else None
    )
