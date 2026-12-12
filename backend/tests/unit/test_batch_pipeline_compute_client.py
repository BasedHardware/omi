"""GPU-safe private RPC composition, bounded bodies and OIDC."""

from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import threading
import json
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
