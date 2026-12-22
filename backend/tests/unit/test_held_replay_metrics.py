"""The same Dart user agent can come from either side of the replay rollout."""

from pathlib import Path

import pytest
from fastapi import FastAPI, Response
from fastapi.testclient import TestClient
from starlette.datastructures import Headers

from utils.observability.held_replay import BODY_BYTES, DOWNLOADS, HeldReplayMetricsMiddleware, _cohort
from utils.other.response_gzip import GatedGZipMiddleware

BASE = '/v2/sync-local-files/held-audio'
WAV = b'RIFF' + bytes(32000)


@pytest.mark.parametrize(
    'platform,build,expected',
    [
        ('ios', '1867', 'legacy'),
        ('ios', '1868', 'backoff_capable'),
        ('ios', '1870', '1870'),
        ('android', '1851', 'legacy'),
        ('android', '1868', 'legacy'),
        ('android', '1869', 'backoff_capable'),
        ('android', '1877', '1877'),
        ('android', '1879', 'backoff_capable'),
        ('ios', '0', 'unknown'),
        ('ios', 'private', 'unknown'),
        ('ios', '9' * 5000, 'unknown'),
    ],
)
def test_platform_specific_release_boundaries(platform, build, expected):
    headers = Headers({'x-app-platform': platform, 'x-app-build': build})
    assert _cohort(headers) == (platform, expected)


def test_version_fallback_and_unknown_platform():
    assert _cohort(Headers({'x-app-platform': 'iOS', 'x-app-version': '1.0.617+1870'})) == ('ios', '1870')
    assert _cohort(Headers({'x-app-platform': 'ios', 'x-app-version': '1.0.617'})) == ('ios', 'unknown')
    assert _cohort(Headers({'x-app-platform': 'private', 'x-app-build': '1877'})) == ('unknown', 'unknown')
    assert _cohort(Headers()) == ('unknown', 'unknown')


def test_count_completed_encoded_bodies_only():
    main = (Path(__file__).parents[2] / 'main.py').read_text()
    assert main.index('app.add_middleware(GatedGZipMiddleware)') < main.index(
        'app.add_middleware(HeldReplayMetricsMiddleware)'
    )
    app = FastAPI()
    app.add_middleware(GatedGZipMiddleware)
    app.add_middleware(HeldReplayMetricsMiddleware)

    @app.get(BASE)
    async def manifest():
        return {'units': []}

    @app.get(BASE + '/{unit}/audio')
    async def audio(unit: str):
        return Response(WAV, media_type='audio/wav') if unit == 'held' else Response(status_code=404)

    count = DOWNLOADS.labels('ios', '1870')
    size = BODY_BYTES.labels('ios', '1870')
    before = count._value.get(), size._value.get()
    headers = {'X-App-Platform': 'ios', 'X-App-Build': '1870', 'User-Agent': 'Dart/3.12 (dart:io)'}
    with TestClient(app, headers=headers) as client:
        assert client.get(BASE).status_code == 200
        assert client.get(BASE + '/gone/audio').status_code == 404
        compressed = client.get(BASE + '/held/audio', headers={'Accept-Encoding': 'gzip'})
        plain = client.get(BASE + '/held/audio', headers={'Accept-Encoding': 'identity'})
    assert compressed.content == plain.content == WAV
    encoded_size = int(compressed.headers['content-length'])
    assert encoded_size < len(WAV)
    assert count._value.get() - before[0] == 2
    assert size._value.get() - before[1] == encoded_size + len(WAV)


@pytest.mark.asyncio
@pytest.mark.parametrize('disconnect', [True, False])
async def test_stream_counts_once_after_last_send(disconnect):
    async def stream(scope, receive, send):
        await send({'type': 'http.response.start', 'status': 200})
        await send({'type': 'http.response.body', 'body': b'ab', 'more_body': True})
        await send({'type': 'http.response.body', 'body': b'c'})

    async def send(message):
        if disconnect and message.get('body') == b'c':
            raise OSError('disconnected')

    scope = {'type': 'http', 'method': 'GET', 'path': BASE + '/held/audio', 'headers': []}
    count = DOWNLOADS.labels('unknown', 'unknown')
    size = BODY_BYTES.labels('unknown', 'unknown')
    before = count._value.get(), size._value.get()
    middleware = HeldReplayMetricsMiddleware(stream)
    if disconnect:
        with pytest.raises(OSError, match='disconnected'):
            await middleware(scope, None, send)
    else:
        await middleware(scope, None, send)
    assert count._value.get() - before[0] == (0 if disconnect else 1)
    assert size._value.get() - before[1] == (0 if disconnect else 3)
