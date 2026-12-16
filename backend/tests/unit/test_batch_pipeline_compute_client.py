"""GPU-safe private RPC composition, bounded bodies and OIDC."""

from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import socket
import threading
from urllib.error import URLError
from unittest.mock import Mock

import pytest

from utils.batch_pipeline.compute_client import ComputeClient, failure_outcome, InvalidReceipt
from utils.batch_pipeline.contracts import LeasedWork
from utils.batch_pipeline.remote_scheduler import RemoteScheduler
from tests.unit.test_batch_pipeline_scheduler import item


def lease():
    return LeasedWork(item('segment', owner='synthetic'), 'lease-token', 1, 100)


def test_oidc_client_sends_only_fenced_ids_and_reuses_short_lived_cached_token():
    token = Mock(return_value='synthetic-service-token')
    seen = []

    def send(request, timeout):
        seen.append((request, timeout))
        return io.BytesIO(json.dumps({'allowed': ['segment'], 'retry_after': {}}).encode())

    client = ComputeClient('https://synthetic.invalid', 'service-audience', 'dev', token=token, send=send)
    assert client([lease()])['allowed'] == ['segment']
    assert client([lease()])['allowed'] == ['segment']
    token.assert_called_once()
    request, timeout = seen[0]
    assert timeout == 9 and request.full_url.endswith('/v2/batch-pipeline/authorize-compute')
    assert request.get_header('X-omi-admission-seconds') == '8.0'
    assert request.get_header('Authorization') == 'Bearer synthetic-service-token'
    assert json.loads(request.data) == {'stage': 'dev', 'leases': [{'segment_id': 'segment', 'token': 'lease-token'}]}
    assert b'synthetic/segment' not in request.data and b'owner_id' not in request.data


def test_admission_host_takes_only_authorize_compute_with_its_url_as_audience():
    # SCA-5987 Track 1A: authorize-compute moves to backend-integration; every other worker RPC stays on sync.
    sync, integration = Mock(return_value='sync-token'), Mock(return_value='integration-token')
    seen = []

    def send(request, timeout):
        seen.append(request)
        if request.full_url.endswith('/commit-wake'):
            return io.BytesIO(json.dumps({'accepted': 1}).encode())
        return io.BytesIO(json.dumps({'allowed': ['segment']}).encode())

    client = ComputeClient(
        'https://sync.invalid',
        'https://sync.invalid',
        'prod',
        token=sync,
        send=send,
        admission_url='https://integration.invalid/',
        admission_token=integration,
    )
    assert client.admission_audience == 'https://integration.invalid'
    client([lease()])
    client([lease()])
    client.commit_wake(['owner'])
    assert [r.full_url for r in seen] == [
        'https://integration.invalid/v2/batch-pipeline/authorize-compute',
        'https://integration.invalid/v2/batch-pipeline/authorize-compute',
        'https://sync.invalid/v2/batch-pipeline/commit-wake',
    ]
    assert [r.get_header('Authorization') for r in seen] == [
        'Bearer integration-token',
        'Bearer integration-token',
        'Bearer sync-token',
    ]
    integration.assert_called_once()
    sync.assert_called_once()


def test_admission_failure_expires_only_the_admission_token():
    sync, integration = Mock(return_value='sync-token'), Mock(return_value='integration-token')
    client = ComputeClient(
        'https://sync.invalid',
        'https://sync.invalid',
        'prod',
        token=sync,
        send=Mock(side_effect=OSError('compute HTTP 401')),
        admission_url='https://integration.invalid',
        admission_token=integration,
    )
    for _ in range(2):
        with pytest.raises(OSError):
            client([lease()])
    assert integration.call_count == 2
    sync.assert_not_called()


def test_non_https_admission_url_refuses_before_any_network():
    with pytest.raises(ValueError):
        ComputeClient(
            'https://sync.invalid', 'aud', 'prod', token=lambda: 't', admission_url='http://integration.invalid'
        )


@pytest.mark.parametrize('admission', [None, ''])
def test_unset_or_empty_admission_env_keeps_authorize_compute_on_the_worker_host(monkeypatch, admission):
    # The worker-env-primary CAS revert removes the key or empties it; both must fall back to sync.
    from utils.batch_pipeline import compute_client

    monkeypatch.setenv('BATCH_PIPELINE_API_URL', 'https://sync.invalid')
    monkeypatch.setenv('BATCH_PIPELINE_WORKER_AUDIENCE', 'https://sync.invalid')
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    if admission is None:
        monkeypatch.delenv('BATCH_PIPELINE_ADMISSION_API_URL', raising=False)
    else:
        monkeypatch.setenv('BATCH_PIPELINE_ADMISSION_API_URL', admission)
    client = compute_client.from_env()
    assert client.url == 'https://sync.invalid/v2/batch-pipeline/authorize-compute'
    assert client.admission_audience == 'https://sync.invalid' and client._admission_source is None


@pytest.mark.parametrize(
    'body',
    [
        {'allowed': ['foreign']},
        {'allowed': 'segment'},
        {'allowed': [], 'retry_after': {'segment': float('nan')}},
        {'allowed': [], 'retry_after': {'segment': -1}},
        {'allowed': [], 'retry_after': {'foreign': 30}},
        {'allowed': [], 'held_reason': {'foreign': 'allowance_exhausted'}},
        {'allowed': [], 'held_reason': {'segment': ''}},
        {'allowed': [], 'held_reason': {'segment': 'unbounded ' * 13}},
        {'allowed': [], 'held_reason': {'segment': 60}},
    ],
)
def test_invalid_authorization_receipt_never_permits_compute(body):
    client = ComputeClient(
        'https://synthetic.invalid',
        'audience',
        'dev',
        token=lambda: 'synthetic',
        send=lambda *args, **kwargs: io.BytesIO(json.dumps(body).encode()),
    )
    with pytest.raises(ValueError):
        client([lease()])


def test_hold_reason_receipt_round_trips_for_the_durable_decision():
    body = {'allowed': [], 'retry_after': {'segment': 60}, 'held_reason': {'segment': 'allowance_exhausted'}}
    client = ComputeClient(
        'https://synthetic.invalid',
        'audience',
        'dev',
        token=lambda: 'synthetic',
        send=lambda *args, **kwargs: io.BytesIO(json.dumps(body).encode()),
    )
    assert client([lease()])['held_reason'] == {'segment': 'allowance_exhausted'}


@pytest.mark.parametrize(
    'error,expected',
    [
        (TimeoutError(), 'timeout'),
        (URLError(TimeoutError()), 'timeout'),
        (ConnectionError(), 'transport'),
    ],
)
def test_client_faults_have_bounded_distinct_outcomes(error, expected):

    assert failure_outcome(error) == expected
    assert failure_outcome(InvalidReceipt()) == 'invalid_receipt'


def test_malformed_json_is_invalid_receipt_and_never_permission():

    client = ComputeClient(
        'https://synthetic.invalid',
        'aud',
        'dev',
        token=lambda: 'synthetic',
        send=lambda *args, **kwargs: io.BytesIO(b'invalid-json'),
    )
    with pytest.raises(InvalidReceipt):
        client([lease()])


def test_deeply_nested_json_is_an_invalid_receipt_not_a_transport_failure():
    client = ComputeClient(
        'https://synthetic.invalid',
        'aud',
        'dev',
        token=lambda: 'synthetic',
        send=lambda *args, **kwargs: io.BytesIO(b'[' * 2000 + b']' * 2000),
    )
    with pytest.raises(InvalidReceipt) as error:
        client([lease()])
    assert failure_outcome(error.value) == 'invalid_receipt'


@pytest.mark.parametrize(
    'url,audience,stage',
    [
        ('', 'aud', 'dev'),
        ('http://example.invalid', 'aud', 'dev'),
        ('https://host.invalid?token=bad', 'aud', 'dev'),
        ('https://user@host.invalid', 'aud', 'dev'),
        ('https://host.invalid', '', 'dev'),
        ('https://host.invalid', 'aud', 'local'),
    ],
)
def test_missing_or_unsafe_configuration_refuses_before_any_network(url, audience, stage):
    with pytest.raises(ValueError):
        ComputeClient(url, audience, stage)


def test_shadow_projection_sends_ephemeral_payload_once_with_oidc():
    sent = []

    def send(request, timeout):
        sent.append((request, timeout))
        return io.BytesIO(b'{"status":"planned","reads":4,"planned_writes":2}')

    client = ComputeClient('https://synthetic.invalid', 'audience', 'dev', token=lambda: 'synthetic', send=send)
    result = client.shadow_project('synthetic-shadow', {'words': [{'word': 'synthetic'}]})
    assert result['status'] == 'planned' and len(sent) == 1
    request, timeout = sent[0]
    assert request.full_url.endswith('/shadow-project') and timeout == 5
    assert request.get_header('Authorization') == 'Bearer synthetic'
    assert json.loads(request.data)['segment_id'] == 'synthetic-shadow'


@pytest.mark.parametrize(
    'raw', [b'x' * 4097, b'{"status":"published"}', b'[]'], ids=['oversized', 'unsafe-status', 'array']
)
def test_shadow_projection_refuses_unbounded_or_invalid_receipts(raw):
    client = ComputeClient(
        'https://synthetic.invalid',
        'audience',
        'dev',
        token=lambda: 'synthetic',
        send=lambda *args, **kwargs: io.BytesIO(raw),
    )
    with pytest.raises(ValueError):
        client.shadow_project('synthetic-shadow', {'words': []})


def test_worker_clients_reuse_one_connection_across_threads_without_replaying_denials():
    peers = []

    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def do_POST(self):
            self.rfile.read(int(self.headers['Content-Length']))
            peers.append(self.client_address)
            data = b'{"version":1,"allowed":["segment"],"leases":[]}'
            self.send_response(503 if len(peers) == 5 else 200)
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        serving = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01})
        serving.start()
        local = f'http://127.0.0.1:{server.server_port}/'
        client = ComputeClient('https://synthetic.invalid', 'audience', 'dev', token=lambda: 'synthetic')
        remote = RemoteScheduler('https://go.invalid', 'audience', token_source=lambda: 'synthetic')
        client.url = remote._url = local
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                assert client([lease()])['allowed'] == ['segment']
                assert pool.submit(client, [lease()]).result(timeout=3)['allowed'] == ['segment']
                assert remote._call('pull', {})['leases'] == []
                assert pool.submit(remote._call, 'pull', {}).result(timeout=3)['leases'] == []
                with pytest.raises(OSError):
                    client([lease()])
            assert len(peers) == 5
            assert peers[0] == peers[1] == peers[4]
            assert peers[2] == peers[3]
        finally:
            client._pool.clear()
            remote._client.close()
            server.shutdown()
            serving.join(timeout=2)


def test_authorize_recovers_once_from_closed_pooled_socket_without_replaying_shadow_recover():
    """Cloud Run idle keep-alive close retries once on authorize, never on shadow_recover."""
    events = []
    ready = threading.Event()
    stop = threading.Event()
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(('127.0.0.1', 0))
    port = sock.getsockname()[1]
    sock.listen(8)
    sock.settimeout(0.2)

    def serve():
        ready.set()
        conn_num = 0
        while not stop.is_set():
            try:
                conn, _ = sock.accept()
            except TimeoutError:
                continue
            conn_num += 1
            with conn:
                conn.settimeout(2.0)
                req_in_conn = 0
                while not stop.is_set():
                    try:
                        data = conn.recv(65536)
                    except TimeoutError:
                        break
                    if not data:
                        break
                    req_in_conn += 1
                    events.append((conn_num, req_in_conn))
                    if conn_num == 1 and req_in_conn == 2:
                        # Simulate Cloud Run closing an idle keep-alive socket with no response.
                        break
                    if conn_num == 2 and req_in_conn == 2:
                        # Drop again on shadow_recover; must NOT retry.
                        break
                    body = b'{"allowed":["segment"],"retry_after":{}}'
                    conn.sendall(
                        b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n'
                        + f'Content-Length: {len(body)}\r\nConnection: keep-alive\r\n\r\n'.encode()
                        + body
                    )

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    ready.wait(timeout=2)
    client = ComputeClient('https://synthetic.invalid', 'audience', 'dev', token=lambda: 'synthetic')
    client.base_url = f'http://127.0.0.1:{port}'
    client.url = f'{client.base_url}/v2/batch-pipeline/authorize-compute'
    try:
        assert client([lease()])['allowed'] == ['segment']
        # Second authorize hits the dropped pooled socket on conn 1, clears pool, retries once on conn 2.
        assert client([lease()])['allowed'] == ['segment']
        # shadow_recover hits dropped pooled socket on conn 2 and raises without retrying.
        with pytest.raises(Exception):
            client.shadow_recover('segment')
        assert events == [(1, 1), (1, 2), (2, 1), (2, 2)]
    finally:
        stop.set()
        client._pool.clear()
        sock.close()
        thread.join(timeout=2)


def _speculative_client(answer):
    token, seen = Mock(return_value='integration-token'), []

    def send(request, timeout):
        seen.append(request)
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(json.dumps(answer).encode())

    client = ComputeClient(
        'https://sync.invalid',
        'https://sync.invalid',
        'prod',
        token=Mock(return_value='sync-token'),
        send=send,
        admission_url='https://integration.invalid',
        admission_token=token,
    )
    return client, seen, token


def test_speculative_call_uses_its_own_route_and_trusts_only_the_echo():
    # SCA-5987 PR B: a server without the route answers 404 and ran no policy.
    client, seen, token = _speculative_client({'speculative': True, 'allowed': ['segment'], 'sync_required': []})
    assert client.speculative([lease()]) == {'allowed': ['segment'], 'sync_required': []}
    assert seen[0].full_url == 'https://integration.invalid/v2/batch-pipeline/authorize-compute-speculative'
    assert seen[0].get_header('Authorization') == 'Bearer integration-token'
    # A 200 without the echo (an older server mapping the path elsewhere) is never a receipt.
    for answer in ({'allowed': ['segment']}, {'speculative': 'true', 'allowed': ['segment'], 'sync_required': []}):
        client, _, _ = _speculative_client(answer)
        assert client.speculative([lease()]) is None


def test_speculative_404_is_unacknowledged_without_dropping_the_token():
    client, seen, token = _speculative_client(OSError('compute HTTP 404'))
    assert client.speculative([lease()]) is None
    assert client.speculative([lease()]) is None
    token.assert_called_once()
    client, _, token = _speculative_client(OSError('compute HTTP 503'))
    with pytest.raises(OSError):
        client.speculative([lease()])


def test_speculative_receipt_is_bounded_to_the_requested_leases():
    client, _, _ = _speculative_client({'speculative': True, 'allowed': ['other'], 'sync_required': []})
    with pytest.raises(InvalidReceipt):
        client.speculative([lease()])
    client, _, _ = _speculative_client({'speculative': True, 'allowed': ['segment']})
    with pytest.raises(InvalidReceipt):
        client.speculative([lease()])
