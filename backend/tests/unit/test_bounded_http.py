"""Exercise decoded byte limits with real HTTPX streams and no external I/O."""

import gzip
from unittest.mock import AsyncMock

import httpx
import pytest

from models.app import App, ExternalIntegration
from utils import app_integrations, apps, http_client as http, mcp_client, webhook_delivery

URL = 'https://plugin.example/rpc'
_REAL_ASYNC_CLIENT = httpx.AsyncClient


class Chunks(httpx.SyncByteStream, httpx.AsyncByteStream):
    def __init__(self, *chunks, expect_abort=False):
        self.chunks = chunks
        self.expect_abort = expect_abort
        self.closed = False

    def __iter__(self):
        yield from self.chunks
        if self.expect_abort:
            pytest.fail('read past the limit')

    async def __aiter__(self):
        for chunk in self:
            yield chunk

    def close(self):
        self.closed = True

    async def aclose(self):
        self.close()


@pytest.mark.asyncio
async def test_async_limit():
    assert await http.read_bounded(httpx.Response(200, stream=Chunks(b'ab', b'cd')), 4) == b'abcd'
    stream = Chunks(b'abcd', b'e', expect_abort=True)
    with pytest.raises(http.ResponseTooLarge):
        await http.read_bounded(httpx.Response(200, stream=stream), 4)
    assert stream.closed

    declared_oversize = Chunks(b'x', expect_abort=True)
    with pytest.raises(http.ResponseTooLarge):
        await http.read_bounded(httpx.Response(200, headers={'content-length': '5'}, stream=declared_oversize), 4)
    assert declared_oversize.closed


def test_sync_limit():
    assert http.read_bounded_sync(httpx.Response(200, stream=Chunks(b'ab', b'cd')), 4) == b'abcd'
    stream = Chunks(b'abcd', b'e', expect_abort=True)
    with pytest.raises(http.ResponseTooLarge):
        http.read_bounded_sync(httpx.Response(200, stream=stream), 4)
    assert stream.closed

    declared_oversize = Chunks(b'x', expect_abort=True)
    with pytest.raises(http.ResponseTooLarge):
        http.read_bounded_sync(httpx.Response(200, headers={'content-length': '5'}, stream=declared_oversize), 4)
    assert declared_oversize.closed

    head_resp = httpx.Response(
        200,
        headers={'content-length': '100000'},
        request=httpx.Request('HEAD', URL),
        stream=Chunks(),
    )
    assert http.read_bounded_sync(head_resp, 4) == b''

    bad_gzip = Chunks(b'not-valid-gzip')
    with pytest.raises(httpx.DecodingError):
        http.read_bounded_sync(httpx.Response(200, headers={'content-encoding': 'gzip'}, stream=bad_gzip), 64)
    assert bad_gzip.closed


@pytest.mark.asyncio
async def test_realtime_oversize_finishes_ownership_effect(monkeypatch):
    events = []

    class Ownership:
        async def check(self):
            events.append('check')

        async def begin(self, effect):
            events.append(('begin', effect))
            return True

        async def finish(self, effect):
            events.append(('finish', effect))
            return True

    app = App(
        id='app-1',
        name='OversizeApp',
        uid='owner-1',
        author='A',
        description='d',
        image='',
        category='other',
        capabilities=['external_integration'],
        external_integration=ExternalIntegration(
            triggers_on='transcript_processed',
            webhook_url='https://plugin.example/hook',
        ),
        enabled=True,
    )
    for name, value in (
        ('get_available_apps', lambda uid, enabled_only=True: [app]),
        ('safe_request_target', lambda url: http.pin_to_resolved_ip(url, '8.8.8.8')),
        ('plugin_transport', lambda app_id: None),
        ('check_delivery', AsyncMock()),
        ('send_bounded', AsyncMock(side_effect=http.ResponseTooLarge())),
        ('record_app_webhook_failure', lambda *a, **k: None),
        ('_handle_webhook_health_action', lambda *a, **k: None),
    ):
        monkeypatch.setattr(app_integrations, name, value)

    seg = {'text': 'hi', 'speaker': 'SPEAKER_00', 'is_user': True, 'start': 0.0, 'end': 1.0}
    await app_integrations._async_trigger_realtime_integrations('user-1', [seg], None, ownership=Ownership())
    assert ('begin', 'app:app-1:webhook') in events
    assert ('finish', 'app:app-1:webhook') in events


@pytest.mark.asyncio
async def test_gzip_bomb_aborts_without_full_decompression():
    bomb = gzip.compress(b'A' * (4 * 1024 * 1024))
    stream = Chunks(bomb, b'tail', expect_abort=True)
    with pytest.raises(http.ResponseTooLarge) as exc_info:
        await http.read_bounded(httpx.Response(200, headers={'content-encoding': 'gzip'}, stream=stream), 1024)
    assert exc_info.value.status_code == 200
    assert stream.closed


def _patch_mcp_wire(monkeypatch, wire):
    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kw: _REAL_ASYNC_CLIENT(transport=wire, **kw))
    monkeypatch.setattr(
        http, 'safe_request_targets_async', AsyncMock(return_value=[http.pin_to_resolved_ip(URL, '8.8.8.8')])
    )
    monkeypatch.setattr(webhook_delivery, 'account_deletion_blocks_user_work', lambda *args, **kw: False)


@pytest.mark.asyncio
async def test_mcp_oversize_401_triggers_auth_required(monkeypatch):
    stream = Chunks(b'x' * (http.TOOL_BODY_CAP + 1), expect_abort=True)
    _patch_mcp_wire(monkeypatch, httpx.MockTransport(lambda request: httpx.Response(401, stream=stream)))
    with pytest.raises(mcp_client.McpAuthenticationRequired):
        await mcp_client._mcp_post(URL, {'id': 1, 'method': 'tools/call'}, uid='u')
    assert stream.closed


@pytest.mark.asyncio
@pytest.mark.parametrize('encoding', ['zstd', 'gzip, gzip'])
async def test_unsupported_or_chained_content_encoding_rejected_without_reading(encoding):
    async_stream = Chunks(b'payload', expect_abort=True)
    with pytest.raises(httpx.DecodingError):
        await http.read_bounded(httpx.Response(200, headers={'content-encoding': encoding}, stream=async_stream), 64)
    assert async_stream.closed

    sync_stream = Chunks(b'payload', expect_abort=True)
    with pytest.raises(httpx.DecodingError):
        http.read_bounded_sync(httpx.Response(200, headers={'content-encoding': encoding}, stream=sync_stream), 64)
    assert sync_stream.closed

    sse_stream = Chunks(b'payload', expect_abort=True)
    with pytest.raises(httpx.DecodingError):
        async for _ in http.iter_decoded_text(
            httpx.Response(200, headers={'content-encoding': encoding}, stream=sse_stream)
        ):
            pass
    assert sse_stream.closed


@pytest.mark.asyncio
async def test_gzip_with_identity_encoding_decodes_bounded():
    raw = b'{"ok":true}'
    body = await http.read_bounded(
        httpx.Response(200, headers={'content-encoding': 'gzip, identity'}, stream=Chunks(gzip.compress(raw))),
        len(raw),
    )
    assert body == raw


@pytest.mark.asyncio
async def test_br_encoding_is_not_rejected_and_enforces_limit(monkeypatch):
    payload = b'{"ok":true}'
    body = await http.read_bounded(
        httpx.Response(200, headers={'content-encoding': 'br'}, stream=Chunks(payload)),
        len(payload),
    )
    assert body == payload
    stream = Chunks(b'x' * 5, b'y', expect_abort=True)
    with pytest.raises(http.ResponseTooLarge):
        await http.read_bounded(httpx.Response(200, headers={'content-encoding': 'br'}, stream=stream), 5)
    assert stream.closed

    # When a brotli library is present, bounded output_buffer_limit is required (never unbounded fallback).
    class _BoundedFakeBrotli:
        class Decompressor:
            def __init__(self):
                self._pending = False

            def process(self, data, *, output_buffer_limit):
                self._pending = True
                return b'A' * output_buffer_limit

            def can_accept_more_data(self):
                return not self._pending

    monkeypatch.setattr(http, '_brotli', _BoundedFakeBrotli)
    bomb_stream = Chunks(b'compressed-bomb', b'tail', expect_abort=True)
    with pytest.raises(http.ResponseTooLarge):
        await http.read_bounded(httpx.Response(200, headers={'content-encoding': 'br'}, stream=bomb_stream), 8)
    assert bomb_stream.closed

    class _UnboundedLegacyBrotli:
        class Decompressor:
            def process(self, data):
                return b'unbounded'

    monkeypatch.setattr(http, '_brotli', _UnboundedLegacyBrotli)
    legacy_stream = Chunks(b'compressed', expect_abort=True)
    with pytest.raises(httpx.DecodingError):
        await http.read_bounded(httpx.Response(200, headers={'content-encoding': 'br'}, stream=legacy_stream), 8)
    assert legacy_stream.closed


def test_bounded_body_decoder_finish_flushes_and_enforces_limit():
    decoder = http._BoundedBodyDecoder('gzip', limit=5, status_code=200)
    flushed = []

    class _FakeDecompressor:
        unconsumed_tail = b''

        def decompress(self, data, max_length):
            return b'abc'

        def flush(self):
            flushed.append(True)
            return b'de'

    decoder._stream._decompressor = _FakeDecompressor()
    decoder.feed(b'wire')
    assert decoder.finish() == b'abcde'
    assert flushed == [True]

    overflow = http._BoundedBodyDecoder('gzip', limit=4, status_code=200)
    overflow._stream._decompressor = _FakeDecompressor()
    overflow.feed(b'wire')
    with pytest.raises(http.ResponseTooLarge):
        overflow.finish()


@pytest.mark.asyncio
async def test_mcp_oauth_endpoints_enforce_body_cap(monkeypatch):
    meta_stream = Chunks(b'x' * (http.TOOL_BODY_CAP + 1), expect_abort=True)
    _patch_mcp_wire(monkeypatch, httpx.MockTransport(lambda request: httpx.Response(200, stream=meta_stream)))
    assert await mcp_client.discover_oauth_metadata(URL, uid='u') is None
    assert meta_stream.closed

    token_stream = Chunks(b'x' * (http.TOOL_BODY_CAP + 1), expect_abort=True)
    _patch_mcp_wire(monkeypatch, httpx.MockTransport(lambda request: httpx.Response(200, stream=token_stream)))
    with pytest.raises(http.ResponseTooLarge):
        await mcp_client.exchange_oauth_code(URL, 'code', 'https://cb', 'client', uid='u')
    assert token_stream.closed


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('status', 'expected'),
    [(401, mcp_client.McpAuthenticationRequired), (400, httpx.HTTPStatusError)],
)
async def test_mcp_sse_oversize_4xx_preserves_rejection(monkeypatch, status, expected):
    post_stream = Chunks(b'x' * (http.TOOL_BODY_CAP + 1), expect_abort=True)

    def handle(request):
        if request.method == 'GET':
            return httpx.Response(200, stream=Chunks(b'event: endpoint\ndata: /rpc\n\n'))
        return httpx.Response(status, stream=post_stream)

    _patch_mcp_wire(monkeypatch, httpx.MockTransport(handle))
    with pytest.raises(expected):
        await mcp_client._call_tool_via_sse(URL, 'tool', {}, uid='u')
    assert post_stream.closed


@pytest.mark.asyncio
async def test_pinned_response_decoded_once(monkeypatch):
    raw = b'{"ok":true}'
    monkeypatch.setattr(
        http, 'safe_request_targets_async', AsyncMock(return_value=[http.pin_to_resolved_ip(URL, '8.8.8.8')])
    )

    def respond(request):
        assert request.headers['host'] == 'plugin.example'
        assert request.headers['accept-encoding'] == 'gzip, deflate'
        assert request.extensions['sni_hostname'] == 'plugin.example'
        return httpx.Response(200, headers={'content-encoding': 'gzip'}, stream=Chunks(gzip.compress(raw)))

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result = await http.pinned_request(client, 'GET', URL, max_bytes=len(raw))
        assert result.raise_for_status().json() == {'ok': True}
        assert result.text == raw.decode()
        assert result.headers['content-encoding'] == 'gzip'
        with pytest.raises(http.ResponseTooLarge):
            await http.pinned_request(client, 'GET', URL, max_bytes=len(raw) - 1)


def test_manifest_aborts_oversize_stream(monkeypatch):
    stream = Chunks(b' ' * 65536, b'x', expect_abort=True)
    wire = httpx.MockTransport(lambda request: httpx.Response(200, stream=stream))
    client = httpx.Client
    monkeypatch.setattr(httpx, 'Client', lambda **kw: client(transport=wire, **kw))
    monkeypatch.setattr(apps, 'safe_request_targets', lambda url: [http.pin_to_resolved_ip(url, '8.8.8.8')])
    assert apps.fetch_app_chat_tools_from_manifest(URL, force_refresh=True) is None
    assert stream.closed


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['post', 'line', 'event', 'gzip_sse'])
async def test_mcp_aborts_oversize_response(monkeypatch, kind):
    if kind == 'gzip_sse':
        chunks = [gzip.compress(b'data: ' + b'x' * (2 * 1024 * 1024) + b'\n\n'), b'tail']
        headers = {'content-encoding': 'gzip'}
    else:
        chunks = [b'x' * 524288, b'x'] if kind != 'event' else [b'data: ' + b'x' * 262144 + b'\n'] * 2
        headers = {}
    stream = Chunks(*chunks, expect_abort=True)
    _patch_mcp_wire(
        monkeypatch, httpx.MockTransport(lambda request: httpx.Response(200, headers=headers, stream=stream))
    )
    payload = {'id': 1, 'method': 'tools/call'}
    with pytest.raises(http.ResponseTooLarge):
        if kind == 'post':
            await mcp_client._mcp_post(URL, payload, uid='u')
        else:
            await mcp_client._sse_send_and_receive_inner(URL, [payload], uid='u')
    assert stream.closed
