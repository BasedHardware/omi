# LIFECYCLE: permanent
"""Socket accounting for the weighted Listen rollout.

Redis holds short-lived capture correlation and settles ends on a common
120-second delay. Every exporter publishes the same revision counters.
"""

import asyncio
import hashlib
import os
import re
import time
from uuid import uuid4

from prometheus_client import REGISTRY, Counter
from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily

from utils.stt.pod_drain import is_draining

# Leave room for the cross-pod write to arrive before settling an on-time resume.
REPORTING_OFFSET_SECONDS = 150
UPGRADE_OUTCOMES = ('accepted', 'client_error', 'server_error')
END_OUTCOMES = ('reconnected', 'ended', 'unclassified', 'planned_reconnected', 'planned_drain', 'planned_unclassified')
TERMINALS = ('pre_runtime', 'initializing', 'explicit_stt_terminal', 'other')
DISPATCHES = ('attempted', 'not_attempted')
SESSION_OUTCOMES = ('transcribed', 'no_transcript', 'too_short', 'excluded')
BACKEND = os.environ.get('LISTEN_ROLLOUT_SLOT', '')
REVISION = os.environ.get('ROLLOUT_POD_TEMPLATE_HASH', '')
NAMESPACE = os.environ.get('LISTEN_ROLLOUT_NAMESPACE', '')
ENABLED = (
    BACKEND in ('a', 'b')
    and os.environ.get('LISTEN_ROLLOUT_TRACK') != 'canary'
    and re.fullmatch(r'[a-z0-9]{1,40}', REVISION) is not None
    and re.fullmatch(r'[a-z0-9-]{1,63}', NAMESPACE) is not None
)

_UPGRADES = Counter(
    'omi_listen_rollout_upgrade_outcomes_total',
    'Listen upgrades handled by the selected slot',
    ('backend', 'revision', 'outcome'),
)
_OBSERVED = Counter(
    'omi_listen_rollout_observed_ends_total', 'Accepted sockets observed ending', ('backend', 'revision')
)
_ERRORS = Counter(
    'omi_listen_rollout_accounting_errors_total',
    'Listen rollout evidence writes or refreshes that failed',
    ('backend', 'revision'),
)
_SESSIONS = Counter(
    'omi_listen_rollout_session_branches_total',
    'Listen runtime session outcomes joined to actual provider dispatch and terminal branches',
    ('backend', 'revision', 'dispatch', 'terminal', 'outcome'),
)
_PREFIX = f'{{listen-rollout:{NAMESPACE}}}:'
_PENDING = _PREFIX + 'pending'
_REVISIONS = _PREFIX + 'revisions'
_ENDS = _PREFIX + 'ends:'
_IDENTITY = f'{BACKEND}:{REVISION}'
_COOKIE = 'omi.listen.rollout'
FRESHNESS_METRIC = 'omi_listen_rollout_accounting_refreshed_at_seconds'

# Fields of a pending member: socket nonce, original identity, and outcome.
# The capture key holds the latest decoded-audio start and latest pending end.
# One resume can claim one interruption, including when writes arrive reversed.
_RECORD = """
local capture, pending = KEYS[1], KEYS[2]
local event, socket, at, member, outcome, identified = unpack(ARGV)
at = tonumber(at)
local function resumed(value)
    return value == 'planned_drain' and 'planned_reconnected' or 'reconnected'
end
if event == 'start' then
    local latest = tonumber(redis.call('HGET', capture, 'start_at') or '-1')
    if at < latest then return end
    redis.call('HSET', capture, 'start_at', at, 'start_socket', socket)
    redis.call('EXPIRE', capture, 245)
    local prior = redis.call('HGET', capture, 'end_member')
    local ended = tonumber(redis.call('HGET', capture, 'end_at') or '-1')
    if prior and at >= ended and at <= ended + 120000 and
        redis.call('HGET', capture, 'end_socket') ~= socket and
        redis.call('ZREM', pending, prior) == 1 then
        local prefix, result = string.match(prior, '^(.*:)([^:]+)$')
        redis.call('ZADD', pending, ended + 122000, prefix .. resumed(result))
        redis.call('HDEL', capture, 'end_member', 'end_at', 'end_socket')
        redis.call('HDEL', capture, 'start_at', 'start_socket')
    end
    return
end
if identified == '1' then
    local start = tonumber(redis.call('HGET', capture, 'start_at') or '-1')
    if start >= at and start <= at + 120000 and
        redis.call('HGET', capture, 'start_socket') ~= socket then
        outcome = resumed(outcome)
        redis.call('HDEL', capture, 'start_at', 'start_socket')
    elseif at >= tonumber(redis.call('HGET', capture, 'end_at') or '-1') then
        redis.call('HSET', capture, 'end_member', member .. outcome, 'end_at', at, 'end_socket', socket)
        redis.call('EXPIRE', capture, 245)
    end
end
redis.call('ZADD', pending, at + 122000, member .. outcome)
"""

_SETTLE = """
local pending, revisions = unpack(KEYS)
local current, ends, limit = unpack(ARGV)
local clock = redis.call('TIME')
local now = tonumber(clock[1]) * 1000 + math.floor(tonumber(clock[2]) / 1000)
redis.call('ZADD', revisions, now, current)
for _, row in ipairs(redis.call('ZRANGEBYSCORE', pending, '-inf', now, 'LIMIT', 0, tonumber(limit))) do
    local identity, outcome = string.match(row, '^[^:]+:(.*):([^:]+)$')
    redis.call('HINCRBY', ends .. identity, outcome, 1)
    redis.call('EXPIRE', ends .. identity, 86400)
    redis.call('ZADD', revisions, now, identity)
    redis.call('ZREM', pending, row)
end
if redis.call('ZCOUNT', pending, '-inf', now) ~= 0 then return {} end
redis.call('ZREMRANGEBYSCORE', revisions, '-inf', now - 86400000)
local snapshot = {clock[1]}
for _, identity in ipairs(redis.call('ZRANGE', revisions, 0, -1)) do
    local values = redis.call('HGETALL', ends .. identity)
    table.insert(snapshot, {identity, values})
end
return snapshot
"""


class Snapshot:
    # Replace the tuple in one operation for the metrics server thread.
    value = (0, {})

    def describe(self):
        return [
            CounterMetricFamily('omi_listen_rollout_socket_ends', '', labels=['backend', 'revision', 'outcome']),
            GaugeMetricFamily(FRESHNESS_METRIC, '', labels=['backend', 'revision']),
        ]

    def collect(self):
        counter = CounterMetricFamily(
            'omi_listen_rollout_socket_ends',
            'Settled socket ends by original socket slot and revision, replicated across exporters',
            labels=['backend', 'revision', 'outcome'],
        )
        refreshed = GaugeMetricFamily(
            FRESHNESS_METRIC, 'Redis socket accounting snapshot time', labels=['backend', 'revision']
        )
        timestamp, values = self.value
        for identity, counts in values.items():
            backend, revision = identity.split(':')
            for outcome in END_OUTCOMES:
                counter.add_metric([backend, revision, outcome], int(counts.get(outcome, 0)))
        refreshed.add_metric([BACKEND, REVISION], timestamp)
        yield counter
        yield refreshed


_SNAPSHOT = Snapshot()
if ENABLED:
    REGISTRY.register(_SNAPSHOT)
    _OBSERVED.labels(BACKEND, REVISION)
    _ERRORS.labels(BACKEND, REVISION)
    for outcome in UPGRADE_OUTCOMES:
        _UPGRADES.labels(BACKEND, REVISION, outcome)
    for dispatch in DISPATCHES:
        for terminal in TERMINALS:
            for outcome in SESSION_OUTCOMES:
                _SESSIONS.labels(BACKEND, REVISION, dispatch, terminal, outcome)


async def _redis(script, keys, args):
    from database.redis_db import get_async_redis_client

    async with asyncio.timeout(0.5):
        client = await get_async_redis_client()
        return await client.eval(script, len(keys), *keys, *args)


async def refresh_forever():
    while True:
        try:
            result = await _redis(_SETTLE, [_PENDING, _REVISIONS], [_IDENTITY, _ENDS, '500'])
            if result:
                timestamp, *rows = result
                _SNAPSHOT.value = (
                    int(timestamp),
                    {identity: dict(zip(fields[::2], fields[1::2])) for identity, fields in rows},
                )
            else:
                _ERRORS.labels(BACKEND, REVISION).inc()
        except Exception:
            _ERRORS.labels(BACKEND, REVISION).inc()
        await asyncio.sleep(5)


class Socket:
    def __init__(self):
        self.nonce = uuid4().hex
        self.capture = None
        self.writes = []
        self.end_seen = False
        self.dispatch = 'not_attempted'
        self.terminal = 'pre_runtime'
        self.session_recorded = False

    def bind_capture(self, uid, capture_id):
        self.terminal = 'other'
        if capture_id:
            self.capture = hashlib.sha256(f'{uid}\0{capture_id}'.encode()).hexdigest()

    async def _write(self, event, at, outcome):
        try:
            await _redis(
                _RECORD,
                [_PREFIX + 'capture:' + (self.capture or self.nonce), _PENDING],
                [event, self.nonce, at, f'{self.nonce}:{_IDENTITY}:', outcome, '1' if self.capture else '0'],
            )
        except Exception:
            _ERRORS.labels(BACKEND, REVISION).inc()

    def first_audio(self):
        if self.capture:
            self.writes.append(asyncio.create_task(self._write('start', time.time_ns() // 1_000_000, '')))

    def end(self, code):
        if self.end_seen:
            return
        self.end_seen = True
        _OBSERVED.labels(BACKEND, REVISION).inc()
        if code == 1012 and is_draining():
            outcome = 'planned_drain' if self.capture else 'planned_unclassified'
        else:
            outcome = 'ended' if self.capture and code is not None else 'unclassified'
        self.writes.append(asyncio.create_task(self._write('end', time.time_ns() // 1_000_000, outcome)))

    def session_outcome(self, outcome):
        if not self.session_recorded:
            self.session_recorded = True
            _SESSIONS.labels(BACKEND, REVISION, self.dispatch, self.terminal, outcome).inc()


def socket_for(websocket):
    if ENABLED:
        return websocket.scope.get(_COOKIE)
    return None


class ListenRolloutMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'websocket' or scope['path'] not in ('/v4/listen', '/v4/web/listen'):
            await self.app(scope, receive, send)
            return
        socket = scope[_COOKIE] = Socket()
        upgrade = None

        def count_upgrade(outcome):
            nonlocal upgrade
            if upgrade is None:
                upgrade = outcome
                _UPGRADES.labels(BACKEND, REVISION, outcome).inc()

        async def observe_receive():
            message = await receive()
            if message['type'] == 'websocket.disconnect':
                if upgrade == 'accepted':
                    socket.end(message.get('code'))
                else:
                    count_upgrade('client_error')
            return message

        async def observe_send(message):
            await send(message)
            if message['type'] == 'websocket.accept':
                count_upgrade('accepted')
            elif message['type'] == 'websocket.http.response.start':
                count_upgrade('server_error' if message['status'] >= 500 else 'client_error')
            elif message['type'] == 'websocket.close':
                if upgrade == 'accepted':
                    socket.end(message.get('code'))
                else:
                    count_upgrade('server_error' if message.get('code') in (1011, 1012, 1013, 1014) else 'client_error')

        try:
            await self.app(scope, observe_receive, observe_send)
        finally:
            count_upgrade('server_error')
            if upgrade == 'accepted':
                socket.end(None)
                socket.session_outcome('excluded')
                if socket.writes:
                    await asyncio.shield(asyncio.gather(*socket.writes))
