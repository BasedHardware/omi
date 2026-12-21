"""REDIS_DB_TLS opts every Redis client into verified TLS; unset keeps plain TCP."""

import datetime
import importlib.util
import ipaddress
import socket
import ssl
import threading
import time
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest
import redis
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from database import proactivity_redis, redis_connection
from utils.llm import vertex_reservation_state
from utils.stt import demand_presence, live_health

BACKEND = Path(__file__).resolve().parents[2]
TLS_ENVS = ('REDIS_DB_TLS', 'REDIS_DB_TLS_CA_CERT', 'PROACTIVITY_REDIS_TLS', 'PROACTIVITY_REDIS_TLS_CA_CERT')
OFF = pytest.mark.parametrize('value', [None, '', '  ', 'false', 'False', '0', 'no', 'off', ' OFF '])
ON = pytest.mark.parametrize('value', ['true', 'TRUE', ' True ', '1', 'yes', 'on'])
INVALID = pytest.mark.parametrize('value', ['treu', 'tls', 'enable', '2', 'y', 'required'])
VERIFIED = {
    'ssl': True,
    'ssl_cert_reqs': 'required',
    'ssl_check_hostname': True,
    'ssl_min_version': ssl.TLSVersion.TLSv1_2,
}


@pytest.fixture(autouse=True)
def redis_env(monkeypatch):
    for name in (*TLS_ENVS, 'REDIS_DB_USERNAME', 'REDIS_DB_PASSWORD', 'PROACTIVITY_REDIS_HOST'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('REDIS_DB_HOST', 'main.example')
    monkeypatch.setenv('REDIS_DB_PORT', '13151')
    monkeypatch.setattr(redis_connection, '_sync_pools', {})
    proactivity_redis._client.cache_clear()
    redis_connection.tls_client_context.cache_clear()
    redis_connection._ca_kwargs.cache_clear()
    yield
    proactivity_redis._client.cache_clear()
    redis_connection.tls_client_context.cache_clear()
    redis_connection._ca_kwargs.cache_clear()


def _set(monkeypatch, name, value):
    if value is not None:
        monkeypatch.setenv(name, value)


# --- configuration ---------------------------------------------------------


@OFF
def test_unset_or_false_sends_no_tls_and_keeps_plain_connections(monkeypatch, value):
    _set(monkeypatch, 'REDIS_DB_TLS', value)
    monkeypatch.setenv('REDIS_DB_TLS_CA_CERT', '/ignored/when/off.pem')
    assert redis_connection.redis_tls_kwargs() == {}
    assert redis_connection.redis_connection_kwargs() == {
        'host': 'main.example',
        'port': 13151,
        'username': 'default',
        'password': None,
        'health_check_interval': 30,
    }
    shared = redis_connection.create_shared_redis_client(**redis_connection.redis_connection_kwargs())
    assert shared.connection_pool.connection_class is redis_connection._Connection
    assert not any(name.startswith('ssl') for name in shared.connection_pool.connection_kwargs)
    bounded = redis_connection.create_bounded_redis_client(0.1)
    assert bounded.connection_pool.connection_class is redis_connection._Connection
    async_client = redis_connection.create_async_redis_client(**redis_connection.redis_connection_kwargs())
    assert async_client.connection_pool.connection_class is redis_connection._AsyncConnection
    assert not any(name.startswith('ssl') for name in async_client.connection_pool.connection_kwargs)


@ON
def test_truthy_selects_verified_ssl_connections(monkeypatch, value):
    _set(monkeypatch, 'REDIS_DB_TLS', value)
    assert redis_connection.redis_tls_kwargs() == VERIFIED
    kwargs = redis_connection.redis_connection_kwargs()
    assert {name: kwargs[name] for name in VERIFIED} == VERIFIED
    shared = redis_connection.create_shared_redis_client(**kwargs)
    pool = shared.connection_pool
    assert pool.connection_class is redis_connection._SSLConnection
    assert 'ssl' not in pool.connection_kwargs
    assert pool.connection_kwargs['ssl_cert_reqs'] == 'required'
    assert pool.connection_kwargs['ssl_check_hostname'] is True
    async_client = redis_connection.create_async_redis_client(**redis_connection.redis_connection_kwargs())
    assert async_client.connection_pool.connection_class is redis_connection._AsyncSSLConnection
    assert 'ssl' not in async_client.connection_pool.connection_kwargs


@INVALID
def test_unknown_flag_values_refuse_instead_of_plain_tcp(monkeypatch, value):
    monkeypatch.setenv('REDIS_DB_TLS', value)
    with pytest.raises(redis_connection.RedisTLSConfigError, match='REDIS_DB_TLS'):
        redis_connection.redis_tls_kwargs()
    with pytest.raises(redis_connection.RedisTLSConfigError):
        redis_connection.redis_connection_kwargs()
    with pytest.raises(redis_connection.RedisTLSConfigError):
        redis_connection.create_bounded_redis_client(0.1)
    assert redis_connection._sync_pools == {}
    monkeypatch.setenv('PROACTIVITY_REDIS_HOST', 'v2.example')
    monkeypatch.delenv('REDIS_DB_TLS')
    monkeypatch.setenv('PROACTIVITY_REDIS_TLS', value)
    with pytest.raises(redis_connection.RedisTLSConfigError, match='PROACTIVITY_REDIS_TLS'):
        proactivity_redis.get_client()


def test_ca_cert_path_is_passed_only_when_set(monkeypatch, certs):
    monkeypatch.setenv('REDIS_DB_TLS', 'true')
    monkeypatch.setenv('REDIS_DB_TLS_CA_CERT', '  ')
    assert 'ssl_ca_certs' not in redis_connection.redis_tls_kwargs()
    monkeypatch.setenv('REDIS_DB_TLS_CA_CERT', f' {certs[0]} ')
    assert redis_connection.redis_tls_kwargs() == {**VERIFIED, 'ssl_ca_certs': str(certs[0])}
    bounded = redis_connection.create_bounded_redis_client(0.1)
    assert bounded.connection_pool.connection_kwargs['ssl_ca_certs'] == str(certs[0])


@pytest.mark.parametrize('escaped', [False, True])
def test_inline_pem_is_passed_as_ca_data(monkeypatch, certs, escaped):
    pem = certs[0].read_text()
    monkeypatch.setenv('REDIS_DB_TLS', 'on')
    monkeypatch.setenv('REDIS_DB_TLS_CA_CERT', pem.strip().replace('\n', '\\n') if escaped else pem)
    kwargs = redis_connection.redis_tls_kwargs()
    assert 'ssl_ca_certs' not in kwargs
    assert kwargs['ssl_ca_data'].strip() == pem.strip()


@pytest.mark.parametrize(
    'ca',
    ['missing', 'not-pem-file', '-----BEGIN CERTIFICATE-----\nnot base64\n-----END CERTIFICATE-----'],
)
def test_unusable_ca_refuses_at_configuration(monkeypatch, tmp_path, ca):
    if ca == 'missing':
        ca = str(tmp_path / 'missing.pem')
    elif ca == 'not-pem-file':
        (tmp_path / 'not.pem').write_text('not a certificate')
        ca = str(tmp_path / 'not.pem')
    monkeypatch.setenv('REDIS_DB_TLS', 'true')
    monkeypatch.setenv('REDIS_DB_TLS_CA_CERT', ca)
    with pytest.raises(redis_connection.RedisTLSConfigError, match='REDIS_DB_TLS_CA_CERT'):
        redis_connection.redis_tls_kwargs()
    # Off never reads the CA.
    monkeypatch.setenv('REDIS_DB_TLS', 'false')
    assert redis_connection.redis_tls_kwargs() == {}


def test_custom_ca_context_holds_only_that_ca(monkeypatch, certs):
    calls = []
    for name in ('load_default_certs', 'set_default_verify_paths'):
        original = getattr(ssl.SSLContext, name)
        monkeypatch.setattr(
            ssl.SSLContext, name, lambda self, *a, _n=name, _o=original, **k: (calls.append(_n), _o(self, *a, **k))[1]
        )
    context = redis_connection.tls_client_context(str(certs[0]))
    assert calls == []
    assert len(context.get_ca_certs()) == 1
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname is True
    assert context.minimum_version == ssl.TLSVersion.TLSv1_2
    redis_connection.tls_client_context(cadata=certs[0].read_text())
    assert calls == []
    # Without a custom CA the system roots apply.
    redis_connection.tls_client_context()
    assert 'load_default_certs' in calls


def test_ssl_connections_keep_the_maxclients_retry():
    assert issubclass(redis_connection._SSLConnection, redis_connection._Connection)
    assert issubclass(redis_connection._SSLConnection, redis.SSLConnection)
    assert issubclass(redis_connection._AsyncSSLConnection, redis_connection._AsyncConnection)
    assert issubclass(redis_connection._AsyncSSLConnection, redis.asyncio.SSLConnection)
    connection = redis_connection._SSLConnection(host='main.example', socket_timeout=0.5)
    assert connection._retry_delays == (0.01,)


def test_tls_and_plain_pools_stay_distinct(monkeypatch):
    plain = redis_connection.create_bounded_redis_client(0.1)
    monkeypatch.setenv('REDIS_DB_TLS', 'true')
    tls = redis_connection.create_bounded_redis_client(0.1)
    assert tls.connection_pool is not plain.connection_pool
    assert redis_connection.create_bounded_redis_client(0.1).connection_pool is tls.connection_pool


def test_each_env_prefix_reads_only_its_own_tls(monkeypatch):
    monkeypatch.setenv('REDIS_DB_TLS', 'true')
    assert redis_connection.redis_connection_kwargs(env_prefix='BPP_WRITE_REDIS_').get('ssl') is None
    monkeypatch.setenv('BPP_WRITE_REDIS_TLS', 'true')
    assert redis_connection.redis_connection_kwargs(env_prefix='BPP_WRITE_REDIS_')['ssl'] is True


def _proactivity_call(monkeypatch):
    monkeypatch.setenv('PROACTIVITY_REDIS_HOST', 'v2.example')
    factory = Mock()
    monkeypatch.setattr(proactivity_redis, 'create_shared_redis_client', factory)
    proactivity_redis.get_client()
    return factory.call_args.kwargs


def test_proactivity_host_uses_only_its_own_tls(monkeypatch, certs):
    monkeypatch.setenv('REDIS_DB_TLS', 'true')
    assert not any(name.startswith('ssl') for name in _proactivity_call(monkeypatch))
    proactivity_redis._client.cache_clear()
    monkeypatch.setenv('PROACTIVITY_REDIS_TLS', 'true')
    monkeypatch.setenv('PROACTIVITY_REDIS_TLS_CA_CERT', str(certs[0]))
    kwargs = _proactivity_call(monkeypatch)
    assert {name: kwargs[name] for name in kwargs if name.startswith('ssl')} == {
        **VERIFIED,
        'ssl_ca_certs': str(certs[0]),
    }


@pytest.mark.parametrize('enabled', [False, True])
@pytest.mark.asyncio
async def test_direct_async_clients_follow_the_env(monkeypatch, enabled):
    if enabled:
        monkeypatch.setenv('REDIS_DB_TLS', 'true')
    expected = VERIFIED if enabled else {}

    def tls_of(factory):
        return {name: value for name, value in factory.call_args.kwargs.items() if name.startswith('ssl')}

    factory = Mock()
    monkeypatch.setattr(vertex_reservation_state, 'create_async_redis_client', factory)
    vertex_reservation_state.ReservationState().client()
    assert tls_of(factory) == expected

    factory = Mock(return_value=AsyncMock(eval=AsyncMock(return_value=1)))
    monkeypatch.setattr(demand_presence, '_client', None)
    monkeypatch.setattr(demand_presence, 'create_async_redis_client', factory)
    await demand_presence.update_presence('user', 'phone', 'visible')
    assert tls_of(factory) == expected

    factory = Mock()
    monkeypatch.setattr(live_health, 'create_async_redis_client', factory)
    live_health.FleetHealth()._redis()
    assert tls_of(factory) == expected


def _probe():
    spec = importlib.util.spec_from_file_location('redis_probe_under_test', BACKEND / 'paging/redis_probe/probe.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@OFF
def test_probe_stays_plain_unless_enabled(monkeypatch, value):
    _set(monkeypatch, 'REDIS_DB_TLS', value)
    assert _probe().tls_context() is None


@ON
def test_probe_enables_verified_tls(monkeypatch, certs, value):
    _set(monkeypatch, 'REDIS_DB_TLS', value)
    context = _probe().tls_context()
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname is True
    assert context.minimum_version == ssl.TLSVersion.TLSv1_2
    for ca in (str(certs[0]), certs[0].read_text(), certs[0].read_text().strip().replace('\n', '\\n')):
        monkeypatch.setenv('REDIS_DB_TLS_CA_CERT', ca)
        assert len(_probe().tls_context().get_ca_certs()) == 1


@INVALID
def test_probe_refuses_unknown_flag_values(monkeypatch, value):
    monkeypatch.setenv('REDIS_DB_TLS', value)
    with pytest.raises(ValueError, match='REDIS_DB_TLS'):
        _probe().tls_context()


def test_probe_refuses_an_unusable_ca(monkeypatch, tmp_path):
    monkeypatch.setenv('REDIS_DB_TLS', 'true')
    monkeypatch.setenv('REDIS_DB_TLS_CA_CERT', str(tmp_path / 'missing.pem'))
    with pytest.raises(ValueError, match='REDIS_DB_TLS_CA_CERT'):
        _probe().tls_context()


# --- real loopback handshakes ----------------------------------------------


def _self_signed(directory: Path, name: str) -> tuple[Path, Path]:
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(hours=1))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address('127.0.0.1'))]), False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
        .sign(key, hashes.SHA256())
    )
    cert_path, key_path = directory / f'{name}.pem', directory / f'{name}.key'
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    return cert_path, key_path


class _StubRedis:
    """Answers PING with PONG and everything else with OK, over TLS or plain TCP."""

    def __init__(self, context: ssl.SSLContext | None) -> None:
        self.context = context
        self.listener = socket.create_server(('127.0.0.1', 0))
        self.port = self.listener.getsockname()[1]
        self.commands: list[bytes] = []
        self.calls: list[list[bytes]] = []
        self.tls_versions: list[str | None] = []
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while True:
            try:
                conn, _ = self.listener.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn: socket.socket) -> None:
        try:
            if self.context is not None:
                conn = self.context.wrap_socket(conn, server_side=True)
                self.tls_versions.append(conn.version())
            stream = conn.makefile('rb')
            while header := stream.readline():
                args = []
                for _ in range(int(header[1:])):
                    size = int(stream.readline()[1:])
                    args.append(stream.read(size + 2)[:-2])
                self.commands.append(args[0].upper())
                self.calls.append(args)
                conn.sendall(b'+PONG\r\n' if args[0].upper() == b'PING' else b'+OK\r\n')
        except (OSError, ValueError, ssl.SSLError):
            pass
        finally:
            conn.close()

    def close(self) -> None:
        self.listener.close()


@pytest.fixture
def certs(tmp_path):
    server_cert, server_key = _self_signed(tmp_path, 'server')
    other_ca, _ = _self_signed(tmp_path, 'other')
    return server_cert, server_key, other_ca


def _stub(monkeypatch, context):
    stub = _StubRedis(context)
    monkeypatch.setenv('OMI_HERMETIC_ALLOW_FAKE_REDIS', '1')
    monkeypatch.setenv('REDIS_DB_HOST', '127.0.0.1')
    monkeypatch.setenv('REDIS_DB_PORT', str(stub.port))
    return stub


@pytest.fixture
def tls_stub(monkeypatch, certs):
    server_cert, server_key, _ = certs
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(server_cert, server_key)
    stub = _stub(monkeypatch, context)
    yield stub
    stub.close()


def test_plain_tcp_still_works_when_tls_is_off(monkeypatch):
    stub = _stub(monkeypatch, None)
    try:
        client = redis_connection.create_shared_redis_client(**redis_connection.redis_connection_kwargs())
        assert client.ping() is True
        assert client.connection_pool.connection_class is redis_connection._Connection
        assert b'PING' in stub.commands
    finally:
        stub.close()


def test_sync_client_completes_a_verified_handshake(monkeypatch, certs, tls_stub):
    monkeypatch.setenv('REDIS_DB_TLS', 'true')
    monkeypatch.setenv('REDIS_DB_TLS_CA_CERT', str(certs[0]))
    client = redis_connection.create_shared_redis_client(**redis_connection.redis_connection_kwargs())
    assert client.ping() is True
    assert client.connection_pool.connection_class is redis_connection._SSLConnection
    assert tls_stub.tls_versions and all(v in ('TLSv1.2', 'TLSv1.3') for v in tls_stub.tls_versions)
    assert b'PING' in tls_stub.commands


@pytest.mark.asyncio
async def test_async_client_completes_a_verified_handshake(monkeypatch, certs, tls_stub):
    monkeypatch.setenv('REDIS_DB_TLS', 'true')
    monkeypatch.setenv('REDIS_DB_TLS_CA_CERT', str(certs[0]))
    client = redis_connection.create_async_redis_client(
        **redis_connection.redis_connection_kwargs(health_check_interval=0)
    )
    try:
        assert await client.ping() is True
        assert client.connection_pool.connection_class is redis_connection._AsyncSSLConnection
        assert tls_stub.tls_versions
    finally:
        await client.aclose()


@pytest.mark.parametrize('escaped', [False, True])
def test_sync_client_handshakes_with_an_inline_pem(monkeypatch, certs, tls_stub, escaped):
    pem = certs[0].read_text()
    monkeypatch.setenv('REDIS_DB_TLS', 'true')
    monkeypatch.setenv('REDIS_DB_TLS_CA_CERT', pem.strip().replace('\n', '\\n') if escaped else pem)
    client = redis_connection.create_shared_redis_client(**redis_connection.redis_connection_kwargs())
    assert client.ping() is True
    assert tls_stub.tls_versions and b'PING' in tls_stub.commands


@pytest.mark.asyncio
async def test_async_client_handshakes_with_an_inline_pem(monkeypatch, certs, tls_stub):
    monkeypatch.setenv('REDIS_DB_TLS', 'true')
    monkeypatch.setenv('REDIS_DB_TLS_CA_CERT', certs[0].read_text())
    client = redis_connection.create_async_redis_client(
        **redis_connection.redis_connection_kwargs(health_check_interval=0)
    )
    try:
        assert await client.ping() is True
        assert tls_stub.tls_versions and b'PING' in tls_stub.commands
    finally:
        await client.aclose()


@pytest.fixture
def system_trusts_server(monkeypatch, certs, tmp_path):
    """Make the server's CA a system root, as a public CA would be."""
    monkeypatch.setenv('SSL_CERT_FILE', str(certs[0]))
    monkeypatch.setenv('SSL_CERT_DIR', str(tmp_path / 'no-system-dir'))


def test_custom_ca_drops_system_roots_sync(monkeypatch, certs, tls_stub, system_trusts_server):
    monkeypatch.setenv('REDIS_DB_TLS', 'true')
    # Control: with system roots the server's certificate is trusted.
    assert redis_connection.create_bounded_redis_client(1.0).ping() is True
    # redis-py's own SSLConnection would still accept it beside a custom CA.
    upstream = redis.Redis(host='127.0.0.1', port=tls_stub.port, ssl=True, ssl_ca_certs=str(certs[2]), socket_timeout=1)
    assert upstream.ping() is True
    upstream.close()
    tls_stub.commands.clear()
    monkeypatch.setenv('REDIS_DB_TLS_CA_CERT', str(certs[2]))
    with pytest.raises(redis.ConnectionError):
        redis_connection.create_bounded_redis_client(1.0).ping()
    monkeypatch.setenv('REDIS_DB_TLS_CA_CERT', certs[2].read_text())
    with pytest.raises(redis.ConnectionError):
        redis_connection.create_bounded_redis_client(1.0).ping()
    assert tls_stub.commands == []


@pytest.mark.asyncio
async def test_custom_ca_drops_system_roots_async(monkeypatch, certs, tls_stub, system_trusts_server):
    monkeypatch.setenv('REDIS_DB_TLS', 'true')
    monkeypatch.setenv('REDIS_DB_TLS_CA_CERT', str(certs[2]))
    client = redis_connection.create_async_redis_client(
        **redis_connection.redis_connection_kwargs(health_check_interval=0), socket_timeout=1.0
    )
    try:
        with pytest.raises(redis.ConnectionError):
            await client.ping()
    finally:
        await client.aclose()
    assert b'PING' not in tls_stub.commands


@pytest.mark.parametrize('ca', ['file', 'inline', 'other'])
def test_probe_ping_over_tls(monkeypatch, certs, tls_stub, tmp_path, ca):
    password = tmp_path / 'password'
    password.write_text('synthetic')
    monkeypatch.setenv('REDIS_PROBE_USERNAME', 'probe')
    monkeypatch.setenv('REDIS_PROBE_PASSWORD_FILE', str(password))
    monkeypatch.setenv('REDIS_DB_TLS', 'true')
    value = {'file': str(certs[0]), 'inline': certs[0].read_text(), 'other': str(certs[2])}[ca]
    monkeypatch.setenv('REDIS_DB_TLS_CA_CERT', value)
    assert _probe().ping(time.monotonic() + 5) is (ca != 'other')
    assert (b'PING' in tls_stub.commands) is (ca != 'other')


@pytest.mark.parametrize(
    'username, auth',
    [
        (None, [b'AUTH', b'synthetic']),
        ('', [b'AUTH', b'synthetic']),
        ('  ', [b'AUTH', b'synthetic']),
        ('probe', [b'AUTH', b'probe', b'synthetic']),
    ],
)
def test_probe_authenticates_with_instance_auth_or_named_user(monkeypatch, certs, tls_stub, tmp_path, username, auth):
    # Memorystore Standard HA: one instance AUTH string, no ACL users. A named
    # user still works for Redis endpoints that have ACL users.
    password = tmp_path / 'password'
    password.write_text('synthetic')
    monkeypatch.delenv('REDIS_PROBE_USERNAME', raising=False)
    _set(monkeypatch, 'REDIS_PROBE_USERNAME', username)
    monkeypatch.setenv('REDIS_PROBE_PASSWORD_FILE', str(password))
    monkeypatch.setenv('REDIS_DB_TLS', 'true')
    monkeypatch.setenv('REDIS_DB_TLS_CA_CERT', str(certs[0]))
    assert _probe().ping(time.monotonic() + 5) is True
    assert [call for call in tls_stub.calls if call[0].upper() == b'AUTH'] == [auth]
    assert tls_stub.commands[-1] == b'PING'


@pytest.mark.parametrize('ca', ['other', 'system'])
def test_sync_client_fails_closed_on_an_untrusted_certificate(monkeypatch, certs, tls_stub, ca):
    monkeypatch.setenv('REDIS_DB_TLS', 'true')
    if ca == 'other':
        monkeypatch.setenv('REDIS_DB_TLS_CA_CERT', str(certs[2]))
    client = redis_connection.create_bounded_redis_client(1.0)
    with pytest.raises(redis.ConnectionError):
        client.ping()
    assert b'PING' not in tls_stub.commands


@pytest.mark.parametrize('ca', ['other', 'system'])
@pytest.mark.asyncio
async def test_async_client_fails_closed_on_an_untrusted_certificate(monkeypatch, certs, tls_stub, ca):
    monkeypatch.setenv('REDIS_DB_TLS', 'true')
    if ca == 'other':
        monkeypatch.setenv('REDIS_DB_TLS_CA_CERT', str(certs[2]))
    client = redis_connection.create_async_redis_client(
        **redis_connection.redis_connection_kwargs(health_check_interval=0), socket_timeout=1.0
    )
    try:
        with pytest.raises(redis.ConnectionError):
            await client.ping()
    finally:
        await client.aclose()
    assert b'PING' not in tls_stub.commands


def test_plain_client_cannot_talk_to_a_tls_server(monkeypatch, tls_stub):
    client = redis_connection.create_bounded_redis_client(0.5)
    with pytest.raises((redis.ConnectionError, redis.TimeoutError)):
        client.ping()
    assert tls_stub.commands == []
