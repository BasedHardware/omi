import time

from aiohttp import ClientSession, WSServerHandshakeError, web
from aiohttp.test_utils import TestServer
import pytest

from pusher import weighted_gateway as gateway
from scripts.pusher_canary_routes import Route, RouteIdentity, RouteSnapshot


def snapshot(route, version='1'):
    return RouteSnapshot(RouteIdentity('dev', 'pusher-route', 'uid'), version, route.encode(), route)


def upstream(slot, close=None):
    async def handler(request):
        socket = web.WebSocketResponse()
        await socket.prepare(request)
        if close:
            await socket.close(code=close, message=b'upstream closed')
            return socket
        await socket.send_str(f'{slot}:{request.rel_url.raw_query_string}')
        async for message in socket:
            await socket.send_bytes(message.data)
        return socket

    app = web.Application()
    app.router.add_get(gateway.PATH, handler)
    return TestServer(app)


@pytest.mark.asyncio
async def test_route_change_and_expiry_preserve_established_streams(monkeypatch):
    monkeypatch.setattr(gateway, 'randbelow', lambda limit: 0)
    deadline = int(time.time()) + 90
    async with upstream('a') as a, upstream('b') as b:
        router = gateway.Gateway({'a': a.make_url('/'), 'b': b.make_url('/')})
        async with TestServer(gateway.create_app(router)) as server, ClientSession() as client:
            endpoint = server.make_url(gateway.PATH + '?uid=x%2B%2Fy')
            async with client.get(server.make_url('/readyz')) as response:
                assert response.status == 503
            router.update(snapshot(Route('a')))
            async with client.ws_connect(endpoint) as incumbent:
                assert await incumbent.receive_str() == 'a:uid=x%2B/y'
                router.update(snapshot(Route('a', 10, 'dispatch', deadline), '2'))
                stage = router.stage
                router.update(snapshot(Route('a', 10, 'dispatch', deadline + 1), '3'))
                assert router.stage is stage
                async with client.ws_connect(endpoint) as candidate:
                    assert (await candidate.receive_str()).startswith('b:')
                    router.update(snapshot(Route('a', 10, 'dispatch', deadline - 120), '4'))
                    async with client.get(server.make_url('/readyz')) as response:
                        assert (await response.json())['share'] == 0
                    async with client.ws_connect(endpoint) as fallback:
                        assert (await fallback.receive_str()).startswith('a:')
                    await incumbent.send_bytes(b'incumbent')
                    assert await incumbent.receive_bytes() == b'incumbent'
                    await candidate.send_bytes(b'candidate')
                    assert await candidate.receive_bytes() == b'candidate'


@pytest.mark.asyncio
async def test_upstream_close_is_forwarded_and_classified(monkeypatch):
    monkeypatch.setattr(gateway, 'randbelow', lambda limit: 0)
    async with upstream('a') as a, upstream('b', close=1011) as b:
        router = gateway.Gateway({'a': a.make_url('/'), 'b': b.make_url('/')})
        router.update(snapshot(Route('a', 10, 'dispatch', int(time.time()) + 90)))
        async with TestServer(gateway.create_app(router)) as server, ClientSession() as client:
            async with client.ws_connect(server.make_url(gateway.PATH)) as socket:
                message = await socket.receive()
                assert message.data == 1011
                assert message.extra == 'upstream closed'
            async with client.get(server.make_url('/metrics')) as response:
                metrics = await response.text()
                assert 'pusher_gateway_upgrade_outcomes_total{outcome="early_upstream_failure",slot="b"} 1.0' in metrics
                assert 'pusher_gateway_upgrade_outcomes_total{outcome="early_upstream_failure",slot="a"} 0.0' in metrics


@pytest.mark.asyncio
async def test_refused_candidate_upgrade_never_retries_incumbent(monkeypatch):
    monkeypatch.setattr(gateway, 'randbelow', lambda limit: 0)
    async with upstream('a') as a, TestServer(web.Application()) as b:
        router = gateway.Gateway({'a': a.make_url('/'), 'b': b.make_url('/')})
        router.update(snapshot(Route('a', 10, 'dispatch', int(time.time()) + 90)))
        async with TestServer(gateway.create_app(router)) as server, ClientSession() as client:
            with pytest.raises(WSServerHandshakeError) as refusal:
                await client.ws_connect(server.make_url(gateway.PATH))
            assert refusal.value.status == 502
            async with client.get(server.make_url('/metrics')) as response:
                metrics = await response.text()
                assert 'pusher_gateway_upgrade_attempts_total{slot="a"} 0.0' in metrics
                assert 'pusher_gateway_upgrade_outcomes_total{outcome="upgrade_failure",slot="b"} 1.0' in metrics


@pytest.mark.asyncio
async def test_cohort_read_uses_admission_minute_and_requires_settlement(monkeypatch):
    from types import SimpleNamespace

    clock = SimpleNamespace(now=600)
    monkeypatch.setattr(gateway, 'time', SimpleNamespace(time=lambda: clock.now))
    router = gateway.Gateway({})
    router.update(snapshot(Route('a', 10, 'dispatch', 780)))
    earlier = router.stage.admit('b', 659, weighted=True)
    later = router.stage.admit('b', 660, weighted=True)
    later.record('success')
    earlier.record('early_upstream_failure')
    async with TestServer(gateway.create_app(router)) as server, ClientSession() as client:
        endpoint = server.make_url('/rollout/cohorts?start=600&end=660')
        clock.now = 719
        async with client.get(endpoint) as response:
            assert response.status == 409
        clock.now = 720
        async with client.get(endpoint) as response:
            assert response.status == 200
            data = await response.json()
            assert data['minutes']['600']['b'] == {
                'attempts': 1,
                'early_upstream_failure': 1,
                'upgrade_failure': 0,
                'success': 0,
            }
            assert '660' not in data['minutes']
