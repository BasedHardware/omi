import asyncio

import pytest

from utils.other.admission_gate import AdmissionGateMiddleware, max_in_flight


def _scope(path='/v2/sync-local-files'):
    return {'type': 'http', 'path': path, 'method': 'POST', 'headers': []}


async def _never_read():
    raise AssertionError('a refused request must not read its body')


def _run(gate, path, receive):
    sent = []

    async def send(message):
        sent.append(message)

    async def call():
        await gate(_scope(path), receive, send)
        return sent[0]['status']

    return call()


def test_request_over_the_cap_is_refused_without_reading_its_body():
    async def scenario():
        release = asyncio.Event()

        async def app(scope, receive, send):
            if scope['path'] == '/v2/sync-local-files':
                await release.wait()
            await send({'type': 'http.response.start', 'status': 200, 'headers': []})
            await send({'type': 'http.response.body', 'body': b''})

        gate = AdmissionGateMiddleware(app, limit=2)
        held = [asyncio.ensure_future(_run(gate, '/v2/sync-local-files', _never_read)) for _ in range(2)]
        await asyncio.sleep(0)
        assert await _run(gate, '/v2/sync-local-files', _never_read) == 503
        assert await _run(gate, '/v1/health', _never_read) == 200
        release.set()
        assert await asyncio.gather(*held) == [200, 200]
        assert await _run(gate, '/v2/sync-local-files', _never_read) == 200

    asyncio.run(scenario())


def test_a_failed_request_releases_its_slot():
    async def app(scope, receive, send):
        raise RuntimeError('boom')

    gate = AdmissionGateMiddleware(app, limit=1)
    for _ in range(2):
        with pytest.raises(RuntimeError):
            asyncio.run(_run(gate, '/v2/sync-local-files', _never_read))
    assert gate.in_flight == 0


@pytest.mark.parametrize('raw,expected', [(None, 0), ('', 0), ('20', 20)])
def test_the_gate_is_off_unless_configured(monkeypatch, raw, expected):
    if raw is None:
        monkeypatch.delenv('HTTP_MAX_IN_FLIGHT', raising=False)
    else:
        monkeypatch.setenv('HTTP_MAX_IN_FLIGHT', raw)
    assert max_in_flight() == expected


@pytest.mark.parametrize('raw', ['twenty', '-1'])
def test_a_bad_limit_fails_startup(monkeypatch, raw):
    monkeypatch.setenv('HTTP_MAX_IN_FLIGHT', raw)
    with pytest.raises(ValueError):
        max_in_flight()
