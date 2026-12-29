"""The page reader connects to the address it checked, on every redirect hop.

DNS and the TCP layer are faked, so the real client, connection pool and request
bytes run without a network call. The fake TCP layer resolves names the way a real
one does: a caller that hands it a hostname triggers a second lookup.
"""

import asyncio
import ipaddress
import socket
import threading

import httpcore
import pytest

from utils import webhook_delivery
from utils.http_client import get_page_reader_client
from utils.retrieval.tools import integration_base, web_tools

PUBLIC_IP = '8.8.8.8'
OTHER_PUBLIC_IP = '1.1.1.1'
PRIVATE_IP = '10.0.0.5'
PRIVATE_ERROR = 'Error: URL resolves to a private or reserved address'


def _response(status: str, *headers: str, body: str = '') -> bytes:
    return '\r\n'.join([f'HTTP/1.1 {status}', f'Content-Length: {len(body)}', *headers, '', body]).encode()


PAGE = _response('200 OK', 'Content-Type: text/html', body='<title>Hello</title><p>Ordinary page</p>')


class _Network:
    def __init__(self):
        self.dns: dict[str, list[list[str]]] = {}  # host -> answers, one per lookup; the last one repeats
        self.replies: dict[str, bytes] = {}  # address -> raw HTTP response
        self.unreachable: set[str] = set()
        self.connected: list[tuple[str, int]] = []
        self.requests: list[bytes] = []
        self.tls_names: list[str] = []

    def getaddrinfo(self, host, port, *args, **kwargs):
        host = host.decode() if isinstance(host, bytes) else host
        try:
            answer = [str(ipaddress.ip_address(host))]
        except ValueError:
            answers = self.dns[host]
            answer = answers.pop(0) if len(answers) > 1 else answers[0]
        return [
            (socket.AF_INET6 if ':' in ip else socket.AF_INET, socket.SOCK_STREAM, 6, '', (ip, port or 0))
            for ip in answer
        ]

    async def connect_tcp(self, _backend, host, port, **kwargs):
        address = self.getaddrinfo(host, port)[0][4][0]
        self.connected.append((address, port))
        if address in self.unreachable:
            raise httpcore.ConnectError('unreachable')
        network = self

        class Stream(httpcore.AsyncMockStream):
            async def write(self, buffer, timeout=None):
                network.requests.append(buffer)

            async def start_tls(self, ssl_context, server_hostname=None, timeout=None):
                network.tls_names.append(server_hostname)
                return self

        return Stream([self.replies[address]])


@pytest.fixture
def network(monkeypatch):
    net = _Network()

    async def connect_tcp(backend, host, port, **kwargs):
        return await net.connect_tcp(backend, host, port, **kwargs)

    monkeypatch.setattr(socket, 'getaddrinfo', net.getaddrinfo)
    monkeypatch.setattr(httpcore.AnyIOBackend, 'connect_tcp', connect_tcp)
    return net


async def _read(url: str) -> str:
    token = integration_base.agent_config_context.set({'configurable': {'user_id': 'uid-1'}})
    try:
        return await web_tools.fetch_url_tool.coroutine(url)
    finally:
        integration_base.agent_config_context.reset(token)


async def test_a_name_that_changes_its_answer_still_goes_to_the_checked_address(network):
    network.dns['page.example'] = [[PUBLIC_IP], [PRIVATE_IP]]
    network.replies = {PUBLIC_IP: PAGE, PRIVATE_IP: _response('200 OK', 'Content-Type: text/html', body='internal')}

    result = await _read('https://page.example/article')

    assert network.connected == [(PUBLIC_IP, 443)]
    assert 'Ordinary page' in result
    assert 'internal' not in result


async def test_a_redirect_target_that_changes_its_answer_goes_to_the_checked_address(network):
    network.dns['start.example'] = [[PUBLIC_IP]]
    network.dns['next.example'] = [[OTHER_PUBLIC_IP], [PRIVATE_IP]]
    network.replies = {
        PUBLIC_IP: _response('302 Found', 'Location: https://next.example/page'),
        OTHER_PUBLIC_IP: PAGE,
        PRIVATE_IP: _response('200 OK', 'Content-Type: text/html', body='internal'),
    }

    result = await _read('https://start.example/')

    assert network.connected == [(PUBLIC_IP, 443), (OTHER_PUBLIC_IP, 443)]
    assert network.tls_names == ['start.example', 'next.example']
    assert 'Ordinary page' in result


@pytest.mark.parametrize('location', ['http://inside.example/', f'http://{PRIVATE_IP}/', 'http://[::1]/'])
async def test_a_redirect_to_a_private_address_is_refused(network, location):
    network.dns['page.example'] = [[PUBLIC_IP]]
    network.dns['inside.example'] = [[PRIVATE_IP]]
    network.replies = {PUBLIC_IP: _response('302 Found', f'Location: {location}')}

    assert await _read('http://page.example/') == PRIVATE_ERROR
    assert network.connected == [(PUBLIC_IP, 80)]


async def test_a_name_with_any_private_answer_is_refused(network):
    network.dns['page.example'] = [[PUBLIC_IP, PRIVATE_IP]]

    assert await _read('https://page.example/') == PRIVATE_ERROR
    assert network.connected == []


async def test_an_ordinary_page_is_requested_by_name_and_read(network):
    network.dns['page.example'] = [[PUBLIC_IP]]
    network.replies = {PUBLIC_IP: PAGE}

    result = await _read('https://page.example:8443/article?id=1')

    assert network.connected == [(PUBLIC_IP, 8443)]
    assert network.tls_names == ['page.example']
    request = network.requests[0].decode()
    assert request.startswith('GET /article?id=1 HTTP/1.1\r\n')
    assert 'host: page.example:8443\r\n' in request.lower()
    assert result.startswith('Content from https://page.example:8443/article?id=1:')
    assert 'Title: Hello' in result and 'Ordinary page' in result


async def test_a_page_on_an_accented_name_is_read(network):
    network.dns['xn--mller-kva.example'] = [[PUBLIC_IP]]
    network.replies = {PUBLIC_IP: PAGE}

    result = await _read('https://müller.example/')

    assert network.tls_names == ['xn--mller-kva.example']
    assert 'Ordinary page' in result


async def test_the_next_checked_address_is_used_when_the_first_is_unreachable(network):
    network.dns['page.example'] = [['2606:4700:4700::1111', PUBLIC_IP]]
    network.unreachable = {'2606:4700:4700::1111'}
    network.replies = {PUBLIC_IP: PAGE}

    assert 'Ordinary page' in await _read('https://page.example/')
    assert network.connected == [('2606:4700:4700::1111', 443), (PUBLIC_IP, 443)]


async def test_redirects_stop_at_the_limit(network):
    network.dns['page.example'] = [[PUBLIC_IP]]
    network.replies = {PUBLIC_IP: _response('302 Found', 'Location: /again')}

    assert await _read('https://page.example/') == 'Error: Too many redirects'
    assert len(network.connected) == web_tools._MAX_REDIRECTS + 1


async def test_page_reads_share_one_bounded_client_and_look_names_up_off_the_database_pool(network, monkeypatch):
    network.replies = {PUBLIC_IP: PAGE}
    network.dns = {f'p{i}.example': [[PUBLIC_IP]] for i in range(24)}
    threads = []
    lookup = network.getaddrinfo

    def recorded(*args, **kwargs):
        threads.append(threading.current_thread().name)
        return lookup(*args, **kwargs)

    monkeypatch.setattr(socket, 'getaddrinfo', recorded)

    results = await asyncio.gather(*(_read(f'https://p{i}.example/') for i in range(24)))

    assert all('Ordinary page' in result for result in results)
    assert threads and all(name.startswith('page-dns') for name in threads)
    pool = get_page_reader_client()._transport._pool
    assert (pool._max_connections, pool._max_keepalive_connections) == (16, 0)


async def test_page_delivery_between_redirects(network, monkeypatch):
    network.dns['start.example'] = [[PUBLIC_IP]]
    network.dns['next.example'] = [[OTHER_PUBLIC_IP]]
    network.replies = {
        PUBLIC_IP: _response('302 Found', 'Location: https://next.example/page'),
        OTHER_PUBLIC_IP: PAGE,
    }
    decisions = iter([False, True])
    monkeypatch.setattr(webhook_delivery, 'account_deletion_blocks_user_work', lambda uid, *, fresh: next(decisions))
    assert 'temporarily unavailable' in await _read('https://start.example/')
    assert network.connected == [(PUBLIC_IP, 443)]
