"""Read-only Finish subscription. The regular leased notes pass owns the prompt and every write."""

import asyncio
import hashlib
import json
import logging
import os
import time
from datetime import datetime, timezone
from functools import lru_cache

from prometheus_client import Counter, Histogram

from utils.conversations.v3 import metrics, policy
from utils.executors import db_executor, run_blocking
from utils.sync.stage import redis_key

logger = logging.getLogger(__name__)
BUCKETS = (0.25, 0.5, 1, 1.5, 2, 2.499, 2.5, 3, 4, 4.999, 5, 7.5, 9.999, 10, 15, 30, 60, 120, 300, 600)
TAPS = Counter('omi_conversations_v3_finish_stream_taps', 'Distinct Finish taps including missing outcomes', ['source'])
TOKEN = Histogram(
    'omi_conversations_v3_finish_first_token_seconds',
    'Tap to first nonempty notes token',
    ['route', 'source'],
    buckets=BUCKETS,
)
VISIBLE = Histogram(
    'omi_conversations_v3_finish_home_visible_seconds',
    'Tap to first rendered Home notes',
    ['route', 'source'],
    buckets=BUCKETS,
)
EVENTS = Counter('omi_conversations_v3_finish_stream_events', 'Finish subscription outcomes', ['outcome'])
ERROR = 'error: {"detail":"finish_unavailable"}\n\n'
TTL = 3600


def enabled():
    return os.getenv('OMI_FINISH_STREAM') == '1'


@lru_cache(maxsize=1)
def _redis():
    from database.redis_connection import create_bounded_redis_client

    return create_bounded_redis_client(0.3)


def key(uid, value):
    digest = hashlib.sha256(f'{uid}:{value}'.encode()).hexdigest()
    return redis_key('finish_stream:' + digest)


def tap(uid, source, at):
    if not enabled() or not isinstance(source, str):
        return
    source = source if source in ('app', 'pendant', 'phone') else 'unknown'
    if at is None:
        TAPS.labels(source).inc()
        EVENTS.labels('missing_tap').inc()
        return
    try:
        if _redis().set(key(uid, round(at.timestamp() * 1000)), source, ex=TTL, nx=True):
            TAPS.labels(source).inc()
    except Exception:
        # Count the denominator even when we cannot correlate the result.
        TAPS.labels(source).inc()
        EVENTS.labels('unmatched').inc()


def observe(uid, tap_ms, elapsed_ms, route, *, token=False):
    if not enabled() or type(tap_ms) is not int or type(elapsed_ms) is not int or not 0 <= elapsed_ms < TTL * 1000:
        return
    try:
        ref = key(uid, tap_ms)
        source = _redis().get(ref)
        if isinstance(source, bytes):
            source = source.decode()
        if source not in ('app', 'phone', 'pendant', 'unknown'):
            EVENTS.labels('unmatched').inc()
            return
        stage = 'token' if token else 'visible'
        if _redis().set(ref + ':' + stage, '1', ex=TTL, nx=True):
            route = route if route in ('native', 'batch', 'held', 'fast', 'parakeet', 'soniox') else 'unknown'
            (TOKEN if token else VISIBLE).labels(route, source).observe(elapsed_ms / 1000)
    except Exception:
        EVENTS.labels('unmatched').inc()


def mark_route(uid, recording_id, route):
    if enabled():
        try:
            _redis().set(key(uid, 'route:' + recording_id), route, ex=TTL)
        except Exception:
            EVENTS.labels('route_error').inc()


def route_for(uid, row):
    ids = row.get('v3_recording_ids') or []
    if ids:
        try:
            markers = _redis().mget([key(uid, 'route:' + rid) for rid in ids])
            for route in ('parakeet', 'soniox', 'held', 'fast'):
                if route in markers or route.encode() in markers:
                    return route
        except Exception:
            return 'unknown'
    return 'native' if row.get(policy.NATIVE_MANUAL_BINDING) else 'batch'


class Publisher:
    """Ephemeral, owner-encrypted sections. Pub/sub carries no durable authority."""

    def __init__(self, uid, row, token):
        self.uid = uid
        binding = row.get(policy.NATIVE_MANUAL_BINDING) or {}
        self.targets = {row['id'], binding.get('recording_id')} - {None}
        self.scope = {'id': row['id'], 'token': token, 'revision': row.get('sync_content_revision')}
        self.first = None

    def first_token(self):
        if not self.first:
            self.first = round(time.time() * 1000)
            self.send('token')

    def __call__(self, markdown):
        self.send('section', text=markdown)

    def send(self, event, **fields):
        try:
            from utils.encryption import encrypt

            body = encrypt(
                json.dumps({**self.scope, 'event': event, 'at': self.first, **fields}, default=str), self.uid
            )
            for target in self.targets:
                channel = key(self.uid, 'row:' + target)
                # Cache only an encrypted locator and first-token timestamp. Never cache preview text.
                if event in ('token', 'stored', 'settled'):
                    _redis().set(channel + ':locator', body, ex=120)
                _redis().publish(channel, body)
        except Exception:
            EVENTS.labels('publish_error').inc()


def visible(row):
    return bool(
        policy.manual_intent(row)
        and row.get('home_hidden') is False
        and not any(row.get(k) for k in ('is_locked', 'deleted', 'discarded', 'recording', 'backfilled'))
    )


def current_preview(uid, cid, message):
    """Recheck the active writer, content revision and native source before forwarding any text."""
    from database import (
        conversations_v3 as store,
        conversations_v3_leases as leases,
        conversations_v3_processing as writers,
    )
    from database.conversation_effect_fence import require_active_account, require_conversation_not_tombstoned
    from google.cloud import firestore

    client = store.get_firestore_client()
    collection = store.user_conversations(client, uid)

    @firestore.transactional
    def check(tx):
        require_active_account(tx, client, uid)
        require_conversation_not_tombstoned(tx, client, uid, cid)
        snapshot = collection.document(cid).get(transaction=tx)
        row = snapshot.to_dict() or {}
        lease = leases.lease_ref(client, uid, 'summary-' + cid).get(transaction=tx).to_dict() or {}
        if not (
            visible(row)
            and row.get('tile_state') == 'writing'
            and row.get('sync_content_revision') == message['revision']
            and row.get('v3_process_fingerprint') == writers.processing_hash(store.decode_row(uid, snapshot))
            and lease.get('token') == message['token']
            and lease.get('until')
            and lease['until'] > datetime.now(timezone.utc)
        ):
            return False
        binding = row.get(policy.NATIVE_MANUAL_BINDING)
        if binding is None:
            return True
        source = binding['recording_id']
        if source not in (row.get('v3_recording_ids') or []):
            return False
        require_conversation_not_tombstoned(tx, client, uid, source)
        raw = collection.document(source).get(transaction=tx).to_dict() or {}
        return policy.native_manual_binding(raw, recording_id=source) == binding

    return check(client.transaction())


async def stream(uid, target, read, tap_ms, *, seconds=90):
    from database.redis_db import get_async_redis_client
    from utils.conversations.v3 import summary
    from utils.encryption import decrypt

    deadline = time.monotonic() + seconds

    def unpack(data):
        if isinstance(data, bytes):
            data = data.decode()
        plaintext = decrypt(data, uid)
        if plaintext == data:
            raise ValueError('unverified event')
        return json.loads(plaintext)

    try:
        client = await get_async_redis_client()
        channel = key(uid, 'row:' + target)
        async with client.pubsub() as sub:
            await sub.subscribe(channel)
            hint = await run_blocking(db_executor, _redis().get, channel + ':locator')
            message = unpack(hint) if hint else None
            while time.monotonic() < deadline:
                cid = message['id'] if message else target
                row = await run_blocking(db_executor, read, uid, cid, allow_recording=cid == target)
                if cid != target and (row.get(policy.NATIVE_MANUAL_BINDING) or {}).get('recording_id') != target:
                    break
                if visible(row) and summary.summary_eligible(row):
                    route = await run_blocking(db_executor, route_for, uid, row)
                    if message and message.get('at') and tap_ms:
                        elapsed = message['at'] - tap_ms
                        if elapsed >= 0:
                            await run_blocking(db_executor, observe, uid, tap_ms, elapsed, route, token=True)
                            tap_ms = None
                    if row.get('tile_state') == 'done' and (
                        metrics.has_committed_summary(row) or row.get('v3_notes_written')
                    ):
                        EVENTS.labels('done').inc()
                        yield summary.done(row, finish_id=cid, route=route)
                        return
                    if (
                        message
                        and message['event'] == 'section'
                        and await run_blocking(db_executor, current_preview, uid, cid, message)
                    ):
                        yield 'section: ' + json.dumps({'id': cid, 'markdown': message['text']}) + '\n\n'
                if row.get('tile_state') == 'failed':
                    break
                # Heartbeats keep the transport alive without polling the conversation.
                while time.monotonic() < deadline:
                    event = await sub.get_message(ignore_subscribe_messages=True, timeout=5)
                    if event:
                        message = unpack(event['data'])
                        break
                    yield ': heartbeat\n\n'
    except Exception as error:
        logger.warning('event=finish_stream outcome=unavailable exception_type=%s', type(error).__name__)
    EVENTS.labels('unavailable').inc()
    yield ERROR
