"""In-cluster admission router for new Pusher WebSockets."""

import asyncio
from collections import OrderedDict
from dataclasses import dataclass
from hashlib import sha256
import logging
import os
from pathlib import Path
from secrets import randbelow
import ssl
import time

from aiohttp import ClientError, ClientSession, ClientTimeout, TraceConfig, WSMsgType, web
from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, CollectorRegistry, Counter, Gauge, generate_latest
from yarl import URL

from scripts.pusher_canary_guard import MAX_STAGE_SECONDS, OUTCOME_SETTLEMENT_SECONDS
from scripts.pusher_canary_routes import MAX_ROUTE_LEASE_SECONDS, Route, RouteIdentity, RouteSnapshot, SLOTS
from utils.async_tasks import create_named_task, drain_tasks, supervise_tasks
from utils.observability.fallback import record_fallback

PATH = '/v1/trigger/listen'
SERVICE_ACCOUNT = Path('/var/run/secrets/kubernetes.io/serviceaccount')
LISTEN_MAX_MESSAGE_BYTES = 1024 * 1024
PUSHER_MAX_MESSAGE_BYTES = 16 * 1024 * 1024
UPGRADE_TIMEOUT = 10
ROUTE_POLL_SECONDS = 2
OUTCOMES = ('success', 'upgrade_failure', 'early_upstream_failure')
logger = logging.getLogger(__name__)


class StageCounters:
    def __init__(self):
        self.observed_at = time.time()
        self.minutes: OrderedDict[int, dict[str, dict[str, int]]] = OrderedDict()
        self.registry = CollectorRegistry()
        self.admitted = Counter(
            'pusher_gateway_upgrade_attempts_total',
            'Upgrade attempts assigned to a slot',
            ['slot'],
            registry=self.registry,
        )
        self.outcomes = Counter(
            'pusher_gateway_upgrade_outcomes_total',
            'Classified upgrade attempts',
            ['slot', 'outcome'],
            registry=self.registry,
        )
        for slot in SLOTS:
            self.admitted.labels(slot)
            for outcome in OUTCOMES:
                self.outcomes.labels(slot, outcome)

    def admit(self, slot: str, timestamp: int, weighted: bool) -> 'Admission':
        self.admitted.labels(slot).inc()
        cohort = None
        if weighted:
            minute = timestamp - timestamp % 60
            if minute not in self.minutes:
                self.minutes[minute] = {name: dict.fromkeys(('attempts', *OUTCOMES), 0) for name in sorted(SLOTS)}
                if len(self.minutes) > MAX_STAGE_SECONDS // 60 + 2:
                    self.minutes.popitem(last=False)
            cohort = self.minutes[minute][slot]
            cohort['attempts'] += 1
        return Admission(self.outcomes, slot, cohort)


@dataclass(frozen=True)
class Admission:
    outcomes: Counter
    slot: str
    cohort: dict[str, int] | None

    def record(self, outcome: str):
        self.outcomes.labels(self.slot, outcome).inc()
        if self.cohort is not None:
            self.cohort[outcome] += 1


@dataclass(frozen=True)
class SocketEnd:
    code: int
    reason: bytes = b''
    source_ended: bool = True


class Gateway:
    def __init__(self, upstreams: dict[str, URL]):
        self.upstreams = upstreams
        self.snapshot: RouteSnapshot | None = None
        self.stage = StageCounters()
        self.client: ClientSession
        self.registry = CollectorRegistry()
        self.handshakes = Gauge(
            'pusher_gateway_inflight_handshakes',
            'Upgrades connecting to a slot',
            ['slot'],
            registry=self.registry,
        )
        self.sockets = Gauge(
            'pusher_gateway_open_sockets',
            'Open Pusher socket pairs',
            ['slot'],
            registry=self.registry,
        )
        for slot in SLOTS:
            self.handshakes.labels(slot)
            self.sockets.labels(slot)
        self.fell_back = False

    def update(self, snapshot: RouteSnapshot):
        previous = self.snapshot
        if previous is None:
            self.stage = StageCounters()
        else:
            if previous.identity != snapshot.identity:
                raise ValueError('Pusher route ConfigMap was replaced')
            old, new = previous.route, snapshot.route
            if (old.stable, old.share, old.dispatch) != (new.stable, new.share, new.dispatch):
                self.stage = StageCounters()
        self.snapshot = snapshot

    def effective_route(self, route: Route, now: int) -> Route:
        expired = bool(route.share and now >= route.lease_until)
        if expired and not self.fell_back:
            record_fallback(
                component='pusher',
                from_mode='weighted',
                to_mode='incumbent',
                reason='route_lease_expired',
                outcome='recovered',
            )
        self.fell_back = expired
        return Route(route.stable) if expired else route

    async def readback(self, request: web.Request) -> web.Response:
        snapshot = self.snapshot
        if snapshot is None:
            raise web.HTTPServiceUnavailable()
        route = self.effective_route(snapshot.route, int(time.time()))
        return web.json_response(
            {
                'resource_version': snapshot.version,
                'fingerprint': sha256(snapshot.encoded.encode()).hexdigest(),
                'stable': route.stable,
                'share': route.share,
                'dispatch': route.dispatch,
                'lease_until': route.lease_until,
                'upstreams': {slot: str(url.origin()) for slot, url in self.upstreams.items()},
            }
        )

    async def metrics(self, request: web.Request) -> web.Response:
        return web.Response(
            body=generate_latest(self.registry) + generate_latest(self.stage.registry) + generate_latest(REGISTRY),
            headers={'Content-Type': CONTENT_TYPE_LATEST},
        )

    async def cohorts(self, request: web.Request) -> web.Response:
        # A completion belongs to its admission minute, even if it settles later.
        snapshot = self.snapshot
        now = int(time.time())
        if snapshot is None or not self.effective_route(snapshot.route, now).share:
            raise web.HTTPServiceUnavailable()
        try:
            start, end = (int(request.query[name]) for name in ('start', 'end'))
        except (KeyError, ValueError):
            raise web.HTTPBadRequest() from None
        if start % 60 or end % 60 or not 0 < end - start <= MAX_STAGE_SECONDS:
            raise web.HTTPBadRequest()
        if (
            start < self.stage.observed_at
            or now < end + OUTCOME_SETTLEMENT_SECONDS
            or now - start > MAX_STAGE_SECONDS + 60
        ):
            raise web.HTTPConflict()
        return web.json_response(
            {
                'resource_version': snapshot.version,
                'dispatch': snapshot.route.dispatch,
                'share': snapshot.route.share,
                'observed_at': self.stage.observed_at,
                'start': start,
                'end': end,
                'minutes': {minute: data for minute, data in self.stage.minutes.items() if start <= minute < end},
            }
        )

    async def upgrade(self, request: web.Request) -> web.StreamResponse:
        # Establish the selected upstream before advertising a successful upgrade.
        downstream = web.WebSocketResponse(
            autoclose=False,
            compress=False,
            max_msg_size=PUSHER_MAX_MESSAGE_BYTES,
            timeout=3,
        )
        if not downstream.can_prepare(request).ok:
            raise web.HTTPBadRequest()
        snapshot = self.snapshot
        if snapshot is None:
            raise web.HTTPServiceUnavailable()
        admitted_at = asyncio.get_running_loop().time()
        now = int(time.time())
        route = self.effective_route(snapshot.route, now)
        slot = route.slot(randbelow(100), now)
        admission = self.stage.admit(slot, now, bool(route.share)) if route is snapshot.route else None
        query = request.rel_url.raw_query_string
        endpoint = URL(f'{self.upstreams[slot].origin()}{PATH}?{query}', encoded=True)
        with self.handshakes.labels(slot).track_inprogress():
            try:
                upstream = await self.client.ws_connect(
                    endpoint,
                    autoclose=False,
                    max_msg_size=LISTEN_MAX_MESSAGE_BYTES,
                )
            except (ClientError, asyncio.TimeoutError):
                if admission:
                    admission.record('upgrade_failure')
                raise web.HTTPBadGateway() from None
            try:
                await downstream.prepare(request)
            except BaseException:
                await upstream.close()
                raise

        with self.sockets.labels(slot).track_inprogress():
            await relay(downstream, upstream, admission, admitted_at)
        return downstream


async def copy_messages(source, destination) -> SocketEnd:
    while True:
        message = await source.receive()
        if message.type == WSMsgType.CLOSE:
            return SocketEnd(message.data or 1000, message.extra.encode())
        try:
            if message.type == WSMsgType.TEXT:
                await destination.send_str(message.data)
            elif message.type == WSMsgType.BINARY:
                await destination.send_bytes(message.data)
            else:
                return SocketEnd(1011)
        except (ClientError, ConnectionError):
            return SocketEnd(1011, source_ended=False)


async def relay(downstream, upstream, admission: Admission | None, admitted_at: float):
    tasks = [
        create_named_task(copy_messages(downstream, upstream), name='pusher-gateway-downstream'),
        create_named_task(copy_messages(upstream, downstream), name='pusher-gateway-upstream'),
    ]
    caller, pusher = tasks
    loop = asyncio.get_running_loop()
    deadline = admitted_at + OUTCOME_SETTLEMENT_SECONDS
    resolved = False

    def finish(outcome: str):
        nonlocal resolved
        if admission and not resolved:
            admission.record(outcome)
            resolved = True

    settlement = loop.call_at(deadline, finish, 'success') if admission else None
    try:
        await supervise_tasks(receive_task=caller, bg_tasks=[pusher], label='pusher-gateway')
        sender = caller if caller.done() else pusher
        close = SocketEnd(1011)
        if not sender.cancelled() and sender.exception() is None:
            close = sender.result()
        caller_ended = (sender is caller) == close.source_ended
        failed = not caller_ended and close.code != 1000 and loop.time() < deadline
        finish('early_upstream_failure' if failed else 'success')
        await drain_tasks(tasks, timeout=3, label='pusher-gateway')
        peer = upstream if caller_ended else downstream
        await peer.close(code=close.code, message=close.reason)
    finally:
        if settlement:
            settlement.cancel()
        await drain_tasks(tasks, timeout=3, label='pusher-gateway')
        await upstream.close()
        await downstream.close()


async def refuse_redirect(session, context, params):
    raise ClientError('Pusher upstream redirected the upgrade')


async def poll_route(gateway: Gateway, name: str):
    # Read the API directly. Projected ConfigMap refresh can exceed the route lease.
    tls = ssl.create_default_context(cafile=str(SERVICE_ACCOUNT / 'ca.crt'))
    namespace = (SERVICE_ACCOUNT / 'namespace').read_text().strip()
    endpoint = URL('https://kubernetes.default.svc').with_path(f'/api/v1/namespaces/{namespace}/configmaps/{name}')
    async with ClientSession(timeout=ClientTimeout(total=ROUTE_POLL_SECONDS)) as client:
        while True:
            try:
                token = (SERVICE_ACCOUNT / 'token').read_text().strip()
                async with client.get(
                    endpoint,
                    ssl=tls,
                    headers={'Authorization': f'Bearer {token}'},
                    allow_redirects=False,
                ) as response:
                    response.raise_for_status()
                    obj = await response.json()
                identity = RouteIdentity(namespace, name, obj['metadata']['uid'])
                snapshot = RouteSnapshot.read(obj, identity)
                if snapshot.route.lease_until > int(time.time()) + MAX_ROUTE_LEASE_SECONDS:
                    raise ValueError('Pusher route deadline exceeds the lease')
                gateway.update(snapshot)
            except (ClientError, asyncio.TimeoutError, OSError, ValueError, TypeError, KeyError) as exc:
                logger.warning('Pusher route refresh failed (%s)', type(exc).__name__)
            await asyncio.sleep(ROUTE_POLL_SECONDS)


def create_app(gateway: Gateway, route_name: str | None = None) -> web.Application:
    async def resources(app):
        trace = TraceConfig()
        trace.on_request_redirect.append(refuse_redirect)
        async with ClientSession(
            timeout=ClientTimeout(total=UPGRADE_TIMEOUT),
            trace_configs=[trace],
        ) as client:
            gateway.client = client
            reader = (
                create_named_task(poll_route(gateway, route_name), name='pusher-route-reader') if route_name else None
            )
            try:
                yield
            finally:
                if reader:
                    await drain_tasks([reader], timeout=3, label='pusher-route-reader')

    app = web.Application()
    app.cleanup_ctx.append(resources)
    app.router.add_get(PATH, gateway.upgrade)
    app.router.add_get('/readyz', gateway.readback)
    app.router.add_get('/metrics', gateway.metrics)
    app.router.add_get('/rollout/cohorts', gateway.cohorts)
    return app


def main():
    upstreams = {slot: URL(os.environ[f'PUSHER_SLOT_{slot.upper()}_URL']) for slot in SLOTS}
    for url in upstreams.values():
        if url.scheme != 'ws' or not url.host or url.path != '/' or url.query or url.fragment or url.user is not None:
            raise ValueError('Pusher slot upstream must be an in-cluster WebSocket origin')
    web.run_app(create_app(Gateway(upstreams), os.environ['PUSHER_ROUTE_CONFIGMAP']), port=8080, access_log=None)


if __name__ == '__main__':
    main()
